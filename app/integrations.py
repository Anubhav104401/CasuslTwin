"""Integration hub: every channel is optional and switched on by its environment variables.

Outbound: Gmail SMTP, Slack (Block Kit + interactive "Apply fix"), Telegram (inline buttons, long polling),
monday.com (GraphQL incident board), Google Sheets (audit ledger), generic JSON webhooks.
Inbound actions (Slack button, Telegram button) go through short-lived signed action tokens.
"""
import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import smtplib
import time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

import httpx

from .config import ROOT, settings

log = logging.getLogger("causaltwin.integrations")
STATE_FILE = ROOT / "data" / "integrations.json"
ACTIONS = {}                     # token -> {"twin": id, "changes": {...}, "exp": ts}
STATS = {"sent": {}, "errors": {}, "last": {}}
BOT = {"username": None}       # filled by telegram_poll via getMe


def _state():
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def _save_state(s):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(s, indent=2))


def action_token(twin_id, changes, ttl=3600):
    tok = secrets.token_urlsafe(9)
    ACTIONS[tok] = {"twin": twin_id, "changes": changes, "exp": time.time() + ttl}
    return tok


def take_action(tok):
    a = ACTIONS.pop(tok, None)
    return a if a and a["exp"] > time.time() else None


def status():
    s = settings
    st = _state()
    return [
        {"id": "gemini", "name": "Google Gemini", "role": "LLM insights + chat", "on": bool(s.gemini_key)},
        {"id": "email", "name": "Gmail SMTP", "role": "HTML incident emails", "on": bool(s.smtp_user and s.smtp_pass)},
        {"id": "slack", "name": "Slack", "role": "Alerts + Apply-fix button", "on": bool(s.slack_webhook),
         "detail": "buttons need SLACK_SIGNING_SECRET + public URL" if s.slack_webhook and not s.slack_signing_secret else None},
        {"id": "telegram", "name": "Telegram bot", "role": "Phone alerts + inline buttons", "on": bool(s.telegram_token),
         "detail": f"{len(set(s.telegram_chat_ids) | set(st.get('telegram_chats', [])))} chat(s) subscribed" if s.telegram_token else None},
        {"id": "monday", "name": "monday.com", "role": "Incident board (GraphQL)", "on": bool(s.monday_token),
         "detail": f"board {st.get('monday_board')}" if st.get("monday_board") else None},
        {"id": "sheets", "name": "Google Sheets", "role": "Audit ledger", "on": bool(s.sheets_webhook or (s.google_sheet_id and Path(s.google_sa_file).exists())),
         "detail": "via Apps Script web app" if s.sheets_webhook else None},
        {"id": "webhook", "name": "Webhooks", "role": "JSON POST to any URL", "on": bool(s.webhook_urls)},
        {"id": "mqtt", "name": "MQTT (HiveMQ)", "role": "Live IoT ingestion", "on": bool(s.mqtt_host)},
        {"id": "prometheus", "name": "Prometheus / Grafana", "role": "/metrics scrape endpoint", "on": True,
         "detail": "token protected" if s.metrics_token else "open (set METRICS_TOKEN)"},
    ]


def _ok(ch):
    STATS["sent"][ch] = STATS["sent"].get(ch, 0) + 1
    STATS["last"][ch] = time.time()


def _err(ch, e):
    STATS["errors"][ch] = STATS["errors"].get(ch, 0) + 1
    log.warning("%s failed: %s", ch, e)


# ---------------------------------------------------------------- message building
def compose(kind, tw, payload):
    """One alert, rendered for every channel. kind: incident | resolved | test."""
    sys_name = tw.scn["name"]
    if kind == "resolved":
        title = f"✅ Resolved · {sys_name}"
        lines = [payload.get("text", "Risk back below threshold.")]
        return {"title": title, "lines": lines, "plan": None, "token": None}
    ins = payload.get("insight", {})
    plan = payload.get("plan")
    title = f"🚨 {tw.scn['failure_label']} risk {payload['risk']:.0%} · {sys_name}" if kind == "incident" else f"🔔 Test alert · {sys_name}"
    lines = [ins.get("headline", "")]
    for d in payload.get("root_cause", {}).get("drivers", [])[:3]:
        up = f" ← {', '.join(u['label'] for u in d['upstream'][:2])}" if d["upstream"] else ""
        lines.append(f"• {d['label']} {d['z']:+.1f}σ, {d['shapley']:.0%} of hazard{up}")
    for a in ins.get("next_actions", [])[:3]:
        lines.append(f"→ {a}")
    token = action_token(tw.id, plan["changes"]) if plan and tw.controllable else None
    return {"title": title, "lines": [x for x in lines if x], "plan": plan, "token": token}


# ---------------------------------------------------------------- channels
def send_email(msg, to=None, greeting=None, unsub=None):
    """Owner alerts go to ALERT_EMAIL_TO; personal subscriptions pass `to`. Returns True when the server accepted it."""
    if not (settings.smtp_user and settings.smtp_pass):
        return False
    try:
        hello = f'<p style="margin:0 0 10px;font-weight:600">{_esc(greeting)}</p>' if greeting else ""
        foot = (f'<p style="color:#6b7280;font-size:12px">You get this because you subscribed on the CausalTwin demo. '
                f'<a href="{unsub}" style="color:#6b7280">Unsubscribe</a></p>') if unsub else ""
        html = f"""<div style="font-family:Segoe UI,Arial;max-width:620px;margin:auto;border:1px solid #e5e7eb;border-radius:14px;overflow:hidden">
        <div style="background:#0b1120;color:#fff;padding:18px 22px;font-size:18px;font-weight:700">{msg['title']}</div>
        <div style="padding:18px 22px;color:#111;font-size:14px;line-height:1.6">{hello}{''.join(f'<p style="margin:6px 0">{l}</p>' for l in msg['lines'])}
        <p style="margin-top:18px"><a href="{settings.public_url}" style="background:#0ea5e9;color:#fff;padding:10px 16px;border-radius:8px;text-decoration:none">Open the twin</a></p>
        <p style="color:#6b7280;font-size:12px">Sent by CausalTwin · causal digital twin</p>{foot}</div></div>"""
        m = MIMEMultipart("alternative")
        m["Subject"], m["From"], m["To"] = msg["title"], f"CausalTwin <{settings.smtp_user}>", to or settings.alert_email_to
        m.attach(MIMEText("\n".join(msg["lines"]), "plain", "utf-8"))
        m.attach(MIMEText(html, "html", "utf-8"))
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as s:
            s.starttls()
            s.login(settings.smtp_user, settings.smtp_pass)
            s.send_message(m)
        _ok("email")
        return True
    except Exception as e:
        _err("email", e)
        return False


async def send_slack(c, msg, url=None, buttons=True, strict=False):
    url = url or settings.slack_webhook
    if not url:
        return
    blocks = [{"type": "header", "text": {"type": "plain_text", "text": msg["title"][:150]}},
              {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(msg["lines"])[:2900]}}]
    btns = [{"type": "button", "text": {"type": "plain_text", "text": "Open twin"}, "url": settings.public_url}]
    if msg["token"] and buttons:
        btns.insert(0, {"type": "button", "style": "primary", "text": {"type": "plain_text", "text": "✅ Apply recommended fix"},
                        "action_id": "apply", "value": msg["token"]})
    blocks.append({"type": "actions", "elements": btns})
    try:
        r = await c.post(url, json={"text": msg["title"], "blocks": blocks})
        r.raise_for_status()
        _ok("slack")
    except Exception as e:
        _err("slack", e)
        if strict:
            raise


async def send_discord(c, msg, url):
    """Personal subscriptions only: Discord channel webhook with a rich embed."""
    embed = {"title": msg["title"][:250], "description": "\n".join(msg["lines"])[:3900], "url": settings.public_url,
             "color": 0xFF5D6C if msg["title"].startswith(("🚨", "⚠")) else 0x34D399}
    try:
        r = await c.post(url, json={"username": "CausalTwin", "embeds": [embed]})
        r.raise_for_status()
        _ok("discord")
    except Exception as e:
        _err("discord", e)
        raise


def telegram_chats():
    return sorted(set(settings.telegram_chat_ids) | set(_state().get("telegram_chats", [])))


async def send_telegram(c, msg, chat_ids=None, strict=False):
    if not settings.telegram_token:
        return
    text = f"<b>{_esc(msg['title'])}</b>\n" + "\n".join(_esc(l) for l in msg["lines"])
    kb = {"inline_keyboard": [[{"text": "✅ Apply fix", "callback_data": f"apply:{msg['token']}"},
                               {"text": "🙈 Ignore", "callback_data": "ignore"}]]} if msg["token"] else None
    for cid in chat_ids or telegram_chats():
        try:
            r = await c.post(f"https://api.telegram.org/bot{settings.telegram_token}/sendMessage",
                             json={"chat_id": cid, "text": text, "parse_mode": "HTML", **({"reply_markup": kb} if kb else {})})
            r.raise_for_status()
            _ok("telegram")
        except Exception as e:
            _err("telegram", e)
            if strict:
                raise


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def _monday(c, query, variables=None):
    r = await c.post("https://api.monday.com/v2", json={"query": query, "variables": variables or {}},
                     headers={"Authorization": settings.monday_token, "API-Version": "2024-10"})
    r.raise_for_status()
    j = r.json()
    if j.get("errors"):
        raise RuntimeError(j["errors"])
    return j["data"]


async def _monday_board(c):
    st = _state()
    if settings.monday_board_id:
        st.setdefault("monday_board", settings.monday_board_id)
    if not st.get("monday_board"):
        d = await _monday(c, 'mutation { create_board (board_name: "CausalTwin Incidents", board_kind: public) { id } }')
        st["monday_board"] = d["create_board"]["id"]
        _save_state(st)
    if not st.get("monday_cols"):
        cols = {}
        for title, typ in (("Risk", "numbers"), ("Root cause", "text"), ("System", "text"), ("Incident status", "status")):
            d = await _monday(c, "mutation ($b: ID!, $t: String!, $ty: ColumnType!) { create_column (board_id: $b, title: $t, column_type: $ty) { id } }",
                              {"b": st["monday_board"], "t": title, "ty": typ})
            cols[title] = d["create_column"]["id"]
        st["monday_cols"] = cols
        _save_state(st)
    return st["monday_board"], st["monday_cols"]


async def monday_incident(c, msg, inc, tw):
    if not settings.monday_token:
        return None
    try:
        board, cols = await _monday_board(c)
        rc = inc["root_cause"]["drivers"][0]["label"] if inc["root_cause"]["drivers"] else ""
        values = {cols["Risk"]: round(inc["peak"] * 100, 1), cols["Root cause"]: rc, cols["System"]: tw.scn["name"],
                  cols["Incident status"]: {"label": "Working on it"}}
        d = await _monday(c, "mutation ($b: ID!, $n: String!, $v: JSON!) { create_item (board_id: $b, item_name: $n, column_values: $v) { id } }",
                          {"b": board, "n": f"{tw.scn['failure_label']} risk {inc['peak']:.0%} · t={inc['t_start']}", "v": json.dumps(values)})
        item = d["create_item"]["id"]
        body = "<b>" + _esc(msg["title"]) + "</b><br>" + "<br>".join(_esc(l) for l in msg["lines"])
        await _monday(c, "mutation ($i: ID!, $b: String!) { create_update (item_id: $i, body: $b) { id } }", {"i": item, "b": body})
        _ok("monday")
        return item
    except Exception as e:
        _err("monday", e)
        return None


async def monday_resolve(c, item, text):
    if not (settings.monday_token and item):
        return
    try:
        board, cols = await _monday_board(c)
        await _monday(c, "mutation ($b: ID!, $i: ID!, $c: String!, $v: String!) { change_simple_column_value (board_id: $b, item_id: $i, column_id: $c, value: $v) { id } }",
                      {"b": board, "i": item, "c": cols["Incident status"], "v": "Done"})
        await _monday(c, "mutation ($i: ID!, $b: String!) { create_update (item_id: $i, body: $b) { id } }", {"i": item, "b": _esc(text)})
        _ok("monday")
    except Exception as e:
        _err("monday", e)


_gtoken = {"tok": None, "exp": 0}


def sheets_append(row):
    if settings.sheets_webhook:              # Apps Script web app: doPost appends the row, then answers with a 302
        try:
            r = httpx.post(settings.sheets_webhook, json={"row": row}, timeout=20, follow_redirects=False)
            if r.status_code >= 400:
                raise RuntimeError(f"HTTP {r.status_code}")
            _ok("sheets")
        except Exception as e:
            _err("sheets", e)
        return
    if not (settings.google_sheet_id and Path(settings.google_sa_file).exists()):
        return
    try:
        if _gtoken["exp"] < time.time() + 60:
            from google.auth.transport.requests import Request
            from google.oauth2 import service_account
            cred = service_account.Credentials.from_service_account_file(
                settings.google_sa_file, scopes=["https://www.googleapis.com/auth/spreadsheets"])
            cred.refresh(Request())
            _gtoken.update(tok=cred.token, exp=cred.expiry.timestamp() if cred.expiry else time.time() + 3000)
        url = f"https://sheets.googleapis.com/v4/spreadsheets/{settings.google_sheet_id}/values/A1:append"
        r = httpx.post(url, params={"valueInputOption": "USER_ENTERED"}, json={"values": [row]},
                       headers={"Authorization": f"Bearer {_gtoken['tok']}"}, timeout=20)
        r.raise_for_status()
        _ok("sheets")
    except Exception as e:
        _err("sheets", e)


async def send_webhooks(c, payload):
    for u in settings.webhook_urls:
        try:
            r = await c.post(u, json=payload)
            r.raise_for_status()
            _ok("webhook")
        except Exception as e:
            _err("webhook", e)


# ---------------------------------------------------------------- fan-out
async def broadcast(kind, tw, payload, inc=None):
    msg = compose(kind, tw, payload)
    async with httpx.AsyncClient(timeout=20) as c:
        tasks = [send_slack(c, msg), send_telegram(c, msg), send_webhooks(c, {"kind": kind, "twin": tw.id, "system": tw.scn["name"],
                                                                              "title": msg["title"], "lines": msg["lines"],
                                                                              "plan": msg["plan"], "ts": time.time()})]
        if kind == "incident" and inc is not None:
            tasks.append(monday_incident(c, msg, inc, tw))
        if kind == "resolved" and inc is not None:
            tasks.append(monday_resolve(c, inc.get("monday_item"), msg["lines"][0]))
        res = await asyncio.gather(*tasks, return_exceptions=True)
        if kind == "incident" and inc is not None and isinstance(res[-1], str):
            inc["monday_item"] = res[-1]
    await asyncio.to_thread(send_email, msg)
    await asyncio.to_thread(sheets_append, [time.strftime("%Y-%m-%d %H:%M:%S"), kind, tw.scn["name"], tw.id,
                                             round(payload.get("risk", 0), 4), msg["title"], " | ".join(msg["lines"])])
    return msg


def ledger(kind, tw, text, extra=""):
    """Audit-ledger row for actions (applied fixes, verifications)."""
    return asyncio.to_thread(sheets_append, [time.strftime("%Y-%m-%d %H:%M:%S"), kind, tw.scn["name"], tw.id, "", text, extra])


# ---------------------------------------------------------------- inbound: Slack + Telegram
def verify_slack(body: bytes, ts: str, sig: str):
    if not settings.slack_signing_secret or not ts or abs(time.time() - int(ts)) > 300:
        return False
    base = f"v0:{ts}:{body.decode()}".encode()
    mine = "v0=" + hmac.new(settings.slack_signing_secret.encode(), base, hashlib.sha256).hexdigest()
    return hmac.compare_digest(mine, sig or "")


async def telegram_poll(on_apply, on_status):
    """Long-polling loop: works without a public URL. /start subscribes a chat, /status replies, buttons apply fixes."""
    if not settings.telegram_token:
        return
    base = f"https://api.telegram.org/bot{settings.telegram_token}"
    offset = 0
    async with httpx.AsyncClient(timeout=40) as c:
        try:
            await c.post(f"{base}/setMyCommands", json={"commands": [{"command": "status", "description": "Current risk and AI insight"},
                                                                     {"command": "start", "description": "Subscribe to alerts"},
                                                                     {"command": "stop", "description": "Stop alerts"}]})
        except Exception:
            pass
        try:
            BOT["username"] = (await c.get(f"{base}/getMe")).json()["result"]["username"]
        except Exception:
            pass
        while True:
            try:
                r = await c.get(f"{base}/getUpdates", params={"timeout": 30, "offset": offset})
                for u in r.json().get("result", []):
                    offset = u["update_id"] + 1
                    if "message" in u:
                        cid = str(u["message"]["chat"]["id"])
                        txt = u["message"].get("text", "")
                        arg = txt.split(maxsplit=1)[1].strip() if " " in txt else ""
                        if txt.startswith("/start") and arg.startswith("sub_"):
                            from . import subscribers
                            sub = subscribers.link_telegram(arg[4:], cid)
                            text = (f"✅ Hi {_esc(sub['name'])}! This chat now gets CausalTwin alerts for your twin "
                                    f"(warning at {sub['threshold']:.0%} risk). Send /stop to unlink, /status for the live picture."
                                    if sub else "That link has expired. Open the alerts panel on the site and press Connect Telegram again.")
                            await c.post(f"{base}/sendMessage", json={"chat_id": cid, "text": text, "parse_mode": "HTML"})
                        elif txt.startswith("/stop"):
                            from . import subscribers
                            subscribers.unlink_telegram(cid)
                            st = _state()
                            st["telegram_chats"] = [x for x in st.get("telegram_chats", []) if x != cid]
                            _save_state(st)
                            await c.post(f"{base}/sendMessage", json={"chat_id": cid, "text": "🔕 Unsubscribed. Send /start any time to come back."})
                        elif txt.startswith("/start"):
                            st = _state()
                            st["telegram_chats"] = sorted(set(st.get("telegram_chats", [])) | {cid})
                            _save_state(st)
                            await c.post(f"{base}/sendMessage", json={"chat_id": cid, "text": "✅ Subscribed to CausalTwin alerts. Send /status any time."})
                        elif txt.startswith("/status"):
                            await c.post(f"{base}/sendMessage", json={"chat_id": cid, "text": on_status(), "parse_mode": "HTML"})
                    elif "callback_query" in u:
                        q = u["callback_query"]
                        data = q.get("data", "")
                        reply = "Ignored."
                        if data.startswith("apply:"):
                            reply = await on_apply(data[6:], "telegram")
                        await c.post(f"{base}/answerCallbackQuery", json={"callback_query_id": q["id"], "text": reply[:190]})
                        await c.post(f"{base}/sendMessage", json={"chat_id": q["message"]["chat"]["id"], "text": reply})
            except asyncio.CancelledError:
                raise
            except Exception as e:
                _err("telegram", e)
                await asyncio.sleep(10)
