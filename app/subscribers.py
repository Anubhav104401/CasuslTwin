"""Personal alert subscriptions: any visitor can route alerts for *their* twin to their own inbox, Telegram,
Slack or Discord, with their own risk threshold.

A subscription belongs to a browser session. It fires an early warning when the watched twin's failure risk
crosses the subscriber's threshold (with hysteresis, so a noisy signal cannot spam), and an all-clear when it
drops back. Abuse guards: strict input validation, per-subscriber cooldowns, a daily e-mail cap, an
unsubscribe link in every e-mail, and webhooks restricted to Slack and Discord hosts.
"""
import re
import secrets
import time

from . import integrations as ig

EMAIL_RE = re.compile(r"^[^@\s<>\"']{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
SLACK_RE = re.compile(r"^https://hooks\.slack\.com/services/[A-Za-z0-9/_-]{10,200}$")
DISCORD_RE = re.compile(r"^https://(discord|discordapp)\.com/api/webhooks/\d{5,30}/[A-Za-z0-9_-]{20,120}$")
MAX_SUBS = 300
EMAIL_DAY_CAP = 250
COOLDOWN_S = 90          # between two warnings to the same person
TEST_GAP_S = 20          # between two test sends
TEST_HOUR_CAP = 8
REARM = 0.08             # risk must fall this far below the threshold before the next warning

ARMED = {}               # subscriber id -> True when above threshold (warning already sent)
EMAIL_DAY = {"day": "", "n": 0}


_CACHE = {"t": 0.0, "v": {}}


def _subs():
    """Read through a 2 s cache: the main loop asks on every tick."""
    if time.time() - _CACHE["t"] > 2:
        _CACHE.update(t=time.time(), v=ig._state().get("subscribers", {}))
    return _CACHE["v"]


def _save(subs):
    st = ig._state()
    st["subscribers"] = subs
    ig._save_state(st)
    _CACHE.update(t=time.time(), v=subs)


def by_session(sid):
    for s in _subs().values():
        if s["sid"] == sid:
            return s
    return None


def public(s):
    """What the browser is allowed to see (no session id, no unsubscribe key)."""
    if not s:
        return None
    hide = ("sid", "key")
    out = {k: v for k, v in s.items() if k not in hide}
    out["slack"] = bool(s.get("slack"))
    out["discord"] = bool(s.get("discord"))
    out["telegram"] = bool(s.get("telegram_chat"))
    out.pop("telegram_chat", None)
    out["telegram_link"] = f"https://t.me/{ig.BOT['username']}?start=sub_{s['id']}" if ig.BOT.get("username") else None
    return out


def upsert(sid, body):
    name = re.sub(r"[<>&\"'\x00-\x1f]", "", (body.get("name") or "").strip())[:40]
    email = (body.get("email") or "").strip()[:254]
    if email and not EMAIL_RE.match(email):
        raise ValueError("That e-mail address doesn't look right.")
    slack = (body.get("slack") or "").strip()
    discord = (body.get("discord") or "").strip()
    if slack and slack != "keep" and not SLACK_RE.match(slack):
        raise ValueError("Slack needs an Incoming Webhook URL (https://hooks.slack.com/services/…).")
    if discord and discord != "keep" and not DISCORD_RE.match(discord):
        raise ValueError("Discord needs a channel webhook URL (https://discord.com/api/webhooks/…).")
    thr = min(max(float(body.get("threshold", 0.6)), 0.3), 0.95)
    watch = "edge" if body.get("watch") == "edge" else "mine"
    subs = _subs()
    cur = by_session(sid)
    if cur is None and len(subs) >= MAX_SUBS:
        raise ValueError("Subscriber limit reached on this demo server.")
    s = cur or {"id": secrets.token_urlsafe(6).replace("-", "x").replace("_", "y"), "sid": sid, "key": secrets.token_urlsafe(12),
                "created": time.time(), "telegram_chat": None, "tests": [], "log": [], "last_sent": 0}
    if email != s.get("email"):
        s["email_ok"] = None
    s.update(name=name or "there", email=email or None, threshold=round(thr, 2), watch=watch,
             resolved=bool(body.get("resolved", True)),
             slack=s.get("slack") if slack == "keep" else (slack or None),
             discord=s.get("discord") if discord == "keep" else (discord or None))
    # saving re-arms the watch; keep a 30 s floor so re-saving can't be used to bypass the cooldown
    s["last_sent"] = min(s.get("last_sent", 0), time.time() - COOLDOWN_S + 30)
    subs[s["id"]] = s
    _save(subs)
    ARMED.pop(s["id"], None)
    return s


def remove(sid=None, sub_id=None, key=None):
    subs = _subs()
    for k, s in list(subs.items()):
        if (sid and s["sid"] == sid) or (sub_id == k and key and secrets.compare_digest(key, s["key"])):
            subs.pop(k)
            _save(subs)
            ARMED.pop(k, None)
            return s
    return None


def link_telegram(sub_id, chat_id):
    subs = _subs()
    s = subs.get(sub_id)
    if not s:
        return None
    s["telegram_chat"] = str(chat_id)
    _save(subs)
    return s


def unlink_telegram(chat_id):
    subs = _subs()
    hit = [s for s in subs.values() if s.get("telegram_chat") == str(chat_id)]
    for s in hit:
        s["telegram_chat"] = None
    if hit:
        _save(subs)
    return len(hit)


def watchers(tid, session_map):
    """Subscribers watching twin `tid` (session_map: sid -> twin id)."""
    out = []
    for s in _subs().values():
        if (s["watch"] == "edge" and tid == "edge") or (s["watch"] == "mine" and session_map.get(s["sid"]) == tid):
            out.append(s)
    return out


def crossings(subs, risk):
    """Return [(sub, 'warning'|'resolved')] for subscribers whose threshold the risk just crossed."""
    fire = []
    now = time.time()
    for s in subs:
        up = ARMED.get(s["id"], False)
        if not up and risk >= s["threshold"]:
            ARMED[s["id"]] = "quiet"
            if now - s.get("last_sent", 0) >= COOLDOWN_S:
                ARMED[s["id"]] = "warned"
                s["last_sent"] = now
                fire.append((s, "warning"))
        elif up and risk < s["threshold"] - REARM:
            ARMED[s["id"]] = False
            if up == "warned" and s.get("resolved"):
                fire.append((s, "resolved"))
    return fire


def test_allowed(s):
    now = time.time()
    recent = [t for t in s.get("tests", []) if now - t < 3600]
    if recent and now - recent[-1] < TEST_GAP_S:
        return f"Give it {int(TEST_GAP_S - (now - recent[-1]))} s before the next test."
    if len(recent) >= TEST_HOUR_CAP:
        return "Test limit reached for this hour."
    return None


def _email_budget():
    d = time.strftime("%Y-%m-%d")
    if EMAIL_DAY["day"] != d:
        EMAIL_DAY.update(day=d, n=0)
    if EMAIL_DAY["n"] >= EMAIL_DAY_CAP:
        return False
    EMAIL_DAY["n"] += 1
    return True


async def deliver(s, msg, kind):
    """Send one message to every channel this person set up; record the outcome per channel."""
    import asyncio

    import httpx
    res = {}
    unsub = f"{ig.settings.public_url}/api/alerts/unsubscribe/{s['id']}?k={s['key']}"
    async with httpx.AsyncClient(timeout=20) as c:
        jobs = {}
        if s.get("telegram_chat") and ig.settings.telegram_token:
            jobs["telegram"] = ig.send_telegram(c, msg, [s["telegram_chat"]], strict=True)
        if s.get("slack"):
            jobs["slack"] = ig.send_slack(c, msg, url=s["slack"], buttons=False, strict=True)
        if s.get("discord"):
            jobs["discord"] = ig.send_discord(c, msg, s["discord"])
        out = await asyncio.gather(*jobs.values(), return_exceptions=True)
        for k, r in zip(jobs, out):
            res[k] = "error" if isinstance(r, Exception) else "sent"
    if s.get("email"):
        if not (ig.settings.smtp_user and ig.settings.smtp_pass):
            res["email"] = "off"
        elif not _email_budget():
            res["email"] = "daily cap"
        else:
            ok = await asyncio.to_thread(ig.send_email, msg, s["email"], f"Hi {s['name']},", unsub)
            res["email"] = "sent" if ok else "error"
    subs = _subs()
    cur = subs.get(s["id"])
    if cur:
        now = time.time()
        if kind == "test":
            cur["tests"] = [t for t in cur.get("tests", []) if now - t < 3600] + [now]
        else:
            cur["last_sent"] = now
        if "email" in res:
            cur["email_ok"] = res["email"] == "sent"
        cur["log"] = ([{"ts": now, "kind": kind, "title": msg["title"], "channels": res}] + cur.get("log", []))[:12]
        _save(subs)
    return res
