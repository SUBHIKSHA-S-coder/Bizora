"""Application settings. Override with environment variables; never hard-code secrets here."""
import os
import secrets
from datetime import timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INSTANCE_DIR = os.path.join(BASE_DIR, "instance")


def _secret_key():
    """OTA_SECRET_KEY if set; otherwise a random key generated once and kept in instance/secret_key
    (that folder is local to your machine and must not be shared or committed)."""
    env = os.environ.get("OTA_SECRET_KEY")
    if env:
        return env
    os.makedirs(INSTANCE_DIR, exist_ok=True)
    path = os.path.join(INSTANCE_DIR, "secret_key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


class Config:
    # The existing business database stays where live_feed.py, live_prices.py and the tests expect it.
    DATABASE = os.environ.get("OTA_DATABASE", os.path.join(BASE_DIR, "order_to_audit.db"))
    SECRET_KEY = _secret_key()

    # Session cookie hardening
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("OTA_HTTPS", "0") == "1"   # set OTA_HTTPS=1 when served over HTTPS
    SESSION_COOKIE_NAME = "ota_session"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)                    # absolute limit
    IDLE_TIMEOUT_MINUTES = int(os.environ.get("OTA_IDLE_MINUTES", "30"))  # logged out after inactivity

    # Login protection
    MAX_FAILED_LOGINS = 5
    LOCKOUT_MINUTES = 15

    # Demo accounts are created with this password on first run (stored only as a hash).
    DEMO_PASSWORD = os.environ.get("OTA_DEMO_PASSWORD", "Demo@2026")

    DASHBOARD_REFRESH_SECONDS = 10
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024        # CSV uploads (Agmarknet prices, invoice rates) up to 5 MB
