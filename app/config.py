"""Settings from environment variables (and an optional .env file). Every integration is optional."""
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv():
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.split(" #", 1)[0]                     # allow "KEY=value   # comment"
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


def env(name, default=""):
    return os.environ.get(name, default).strip()


class Settings:
    public_url = env("PUBLIC_URL") or (f"https://{env('DUCKDNS_SUBDOMAIN')}.duckdns.org" if env("DUCKDNS_SUBDOMAIN") else "http://localhost:8000")
    database_url = env("DATABASE_URL", f"sqlite:///{ROOT / 'data' / 'causaltwin.db'}")
    api_key = env("API_KEY") or secrets.token_urlsafe(18)          # machine endpoints (ingest, admin)
    metrics_token = env("METRICS_TOKEN")                             # protects /metrics when set
    max_sessions = int(env("MAX_SESSIONS", "12"))
    alert_threshold = float(env("ALERT_THRESHOLD", "0.75"))
    alert_cooldown_s = int(env("ALERT_COOLDOWN_S", "600"))
    # LLM
    gemini_key = env("GEMINI_API_KEY")
    gemini_model = env("GEMINI_MODEL", "gemini-flash-latest")
    # notifications
    smtp_host = env("SMTP_HOST", "smtp.gmail.com")
    smtp_port = int(env("SMTP_PORT", "587"))
    smtp_user = env("SMTP_USER")
    smtp_pass = env("SMTP_PASS").replace(" ", "")
    alert_email_to = env("ALERT_EMAIL_TO") or env("SMTP_USER")
    slack_webhook = env("SLACK_WEBHOOK_URL")
    slack_signing_secret = env("SLACK_SIGNING_SECRET")
    telegram_token = env("TELEGRAM_BOT_TOKEN")
    telegram_chat_ids = [c for c in env("TELEGRAM_CHAT_IDS").split(",") if c]
    monday_token = env("MONDAY_API_TOKEN")
    monday_board_id = env("MONDAY_BOARD_ID")
    google_sheet_id = env("GOOGLE_SHEET_ID")
    sheets_webhook = env("SHEETS_WEBHOOK_URL")                     # Apps Script web app (no service-account key needed)
    google_sa_file = env("GOOGLE_SA_FILE", str(ROOT / "secrets" / "google-service-account.json"))
    webhook_urls = [u for u in env("WEBHOOK_URLS").split(",") if u]
    # MQTT
    mqtt_host = env("MQTT_HOST")
    mqtt_port = int(env("MQTT_PORT", "8883"))
    mqtt_user = env("MQTT_USER")
    mqtt_pass = env("MQTT_PASS")
    mqtt_topic = env("MQTT_TOPIC", "causaltwin/edge/cnc-01/telemetry")
    mqtt_tls = env("MQTT_TLS", "1") != "0"


settings = Settings()
