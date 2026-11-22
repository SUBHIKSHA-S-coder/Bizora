"""Authentication: password hashes live in a separate `user_credentials` table.

* Passwords are hashed with Werkzeug (scrypt). Plain-text passwords are never stored or logged.
* The existing `users` table (user_id, username, full_name, role, is_active) is only READ.
* Account lockout after repeated failures, forced password change after an admin reset,
  and a session_version that logs out every other session when a password changes.
"""
import re
import secrets
from datetime import datetime, timedelta
from werkzeug.security import generate_password_hash, check_password_hash

SCHEMA = """
CREATE TABLE IF NOT EXISTS user_credentials (
    user_id              TEXT PRIMARY KEY REFERENCES users(user_id),
    password_hash        TEXT NOT NULL,
    is_enabled           INTEGER NOT NULL DEFAULT 1,
    must_change_password INTEGER NOT NULL DEFAULT 0,
    failed_attempts      INTEGER NOT NULL DEFAULT 0,
    locked_until         TEXT,
    session_version      INTEGER NOT NULL DEFAULT 1,
    password_changed_at  TEXT,
    last_login_at        TEXT,
    created_at           TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    event_time TEXT NOT NULL,
    user_id    TEXT,
    username   TEXT,
    event      TEXT NOT NULL,
    ip_address TEXT,
    detail     TEXT
);
CREATE INDEX IF NOT EXISTS ix_auth_audit_time ON auth_audit_log (event_time);
"""

# Constant-time defence: verify against this when the username does not exist,
# so a wrong username takes as long as a wrong password.
_DUMMY_HASH = generate_password_hash(secrets.token_hex(16))


def now():
    return datetime.now().replace(microsecond=0)


def iso(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def init(con, demo_password):
    """Create the two auth tables if missing and give every existing user without a credential
    a hashed demo password. Existing tables are not altered. Returns the number of users seeded."""
    con.executescript(SCHEMA)
    missing = con.execute("SELECT u.user_id FROM users u LEFT JOIN user_credentials c USING(user_id) "
                          "WHERE c.user_id IS NULL").fetchall()
    for (uid,) in missing:
        con.execute("INSERT INTO user_credentials (user_id, password_hash, created_at, password_changed_at) VALUES (?,?,?,?)",
                    (uid, generate_password_hash(demo_password), iso(now()), iso(now())))
    con.commit()
    return len(missing)


def log(con, event, user_id=None, username=None, ip=None, detail=None):
    con.execute("INSERT INTO auth_audit_log (event_time, user_id, username, event, ip_address, detail) VALUES (?,?,?,?,?,?)",
                (iso(now()), user_id, username, event, ip, detail))
    con.commit()


def password_problems(password, username=""):
    p = []
    if len(password) < 8: p.append("at least 8 characters")
    if not re.search(r"[A-Za-z]", password): p.append("a letter")
    if not re.search(r"\d", password): p.append("a number")
    if username and username.lower() in password.lower(): p.append("not contain the username")
    return p


class LoginResult:
    def __init__(self, ok, user=None, message="", must_change=False):
        self.ok, self.user, self.message, self.must_change = ok, user, message, must_change


GENERIC_FAIL = "Invalid username or password."


def authenticate(con, username, password, ip, max_failed, lockout_minutes):
    username = (username or "").strip()
    row = con.execute("SELECT u.user_id, u.username, u.full_name, u.role, u.is_active, c.* FROM users u "
                      "JOIN user_credentials c USING(user_id) WHERE lower(u.username) = lower(?)", (username,)).fetchone()
    if row is None:
        check_password_hash(_DUMMY_HASH, password or "")
        log(con, "LOGIN_FAILED", None, username[:60], ip, "unknown username")
        return LoginResult(False, message=GENERIC_FAIL)

    t = now()
    if row["locked_until"] and datetime.fromisoformat(row["locked_until"]) > t:
        mins = int((datetime.fromisoformat(row["locked_until"]) - t).total_seconds() // 60) + 1
        log(con, "LOGIN_BLOCKED", row["user_id"], row["username"], ip, "account locked")
        return LoginResult(False, message=f"Too many failed attempts. Try again in {mins} minute{'s' if mins > 1 else ''}.")

    if not check_password_hash(row["password_hash"], password or ""):
        fails = row["failed_attempts"] + 1
        if fails >= max_failed:
            until = t + timedelta(minutes=lockout_minutes)
            con.execute("UPDATE user_credentials SET failed_attempts = 0, locked_until = ? WHERE user_id = ?", (iso(until), row["user_id"]))
            con.commit()
            log(con, "ACCOUNT_LOCKED", row["user_id"], row["username"], ip, f"{fails} failed attempts; locked {lockout_minutes} min")
            return LoginResult(False, message=f"Too many failed attempts. Account locked for {lockout_minutes} minutes.")
        con.execute("UPDATE user_credentials SET failed_attempts = ? WHERE user_id = ?", (fails, row["user_id"]))
        con.commit()
        log(con, "LOGIN_FAILED", row["user_id"], row["username"], ip, f"wrong password ({fails}/{max_failed})")
        return LoginResult(False, message=GENERIC_FAIL)

    if not row["is_active"] or not row["is_enabled"]:
        log(con, "LOGIN_FAILED", row["user_id"], row["username"], ip, "account disabled")
        return LoginResult(False, message=GENERIC_FAIL)

    con.execute("UPDATE user_credentials SET failed_attempts = 0, locked_until = NULL, last_login_at = ? WHERE user_id = ?",
                (iso(t), row["user_id"]))
    con.commit()
    log(con, "LOGIN_SUCCESS", row["user_id"], row["username"], ip)
    return LoginResult(True, user=dict(row), must_change=bool(row["must_change_password"]))


def load_session_user(con, user_id):
    """Fresh from the database on every request, so disabling an account or changing a password takes effect at once."""
    row = con.execute("SELECT u.user_id, u.username, u.full_name, u.role, u.is_active, c.is_enabled, c.session_version, "
                      "c.must_change_password, c.last_login_at, s.salesman_id, s.territory FROM users u "
                      "JOIN user_credentials c USING(user_id) LEFT JOIN salesmen s ON s.user_id = u.user_id WHERE u.user_id = ?",
                      (user_id,)).fetchone()
    return dict(row) if row else None


def change_password(con, user_id, current, new, ip):
    row = con.execute("SELECT c.password_hash, u.username FROM user_credentials c JOIN users u USING(user_id) WHERE user_id=?",
                      (user_id,)).fetchone()
    if not row or not check_password_hash(row["password_hash"], current or ""):
        log(con, "PASSWORD_CHANGE_FAILED", user_id, row["username"] if row else None, ip, "wrong current password")
        return False, "Current password is incorrect."
    probs = password_problems(new or "", row["username"])
    if probs:
        return False, "New password must have " + ", ".join(probs) + "."
    if check_password_hash(row["password_hash"], new):
        return False, "New password must be different from the current one."
    con.execute("UPDATE user_credentials SET password_hash=?, must_change_password=0, password_changed_at=?, "
                "session_version = session_version + 1 WHERE user_id=?", (generate_password_hash(new), iso(now()), user_id))
    con.commit()
    log(con, "PASSWORD_CHANGED", user_id, row["username"], ip)
    return True, "Password changed. Other sessions of this account have been signed out."


def admin_reset_password(con, admin, target_user_id, new_password, ip):
    u = con.execute("SELECT username FROM users WHERE user_id=?", (target_user_id,)).fetchone()
    if not u:
        return False, "User not found."
    probs = password_problems(new_password or "", u["username"])
    if probs:
        return False, "Temporary password must have " + ", ".join(probs) + "."
    con.execute("UPDATE user_credentials SET password_hash=?, must_change_password=1, failed_attempts=0, locked_until=NULL, "
                "password_changed_at=?, session_version = session_version + 1 WHERE user_id=?",
                (generate_password_hash(new_password), iso(now()), target_user_id))
    con.commit()
    log(con, "PASSWORD_RESET", target_user_id, u["username"], ip, f"by {admin['username']}; must change at next login")
    return True, f"Temporary password set for {u['username']}. They must change it at next login."


def admin_set_enabled(con, admin, target_user_id, enabled, ip):
    if target_user_id == admin["user_id"] and not enabled:
        return False, "You cannot disable your own account."
    u = con.execute("SELECT username FROM users WHERE user_id=?", (target_user_id,)).fetchone()
    if not u:
        return False, "User not found."
    con.execute("UPDATE user_credentials SET is_enabled=?, session_version = session_version + 1 WHERE user_id=?",
                (1 if enabled else 0, target_user_id))
    con.commit()
    log(con, "ACCOUNT_ENABLED" if enabled else "ACCOUNT_DISABLED", target_user_id, u["username"], ip, f"by {admin['username']}")
    return True, f"{u['username']} {'enabled' if enabled else 'disabled'}."


def admin_unlock(con, admin, target_user_id, ip):
    u = con.execute("SELECT username FROM users WHERE user_id=?", (target_user_id,)).fetchone()
    if not u:
        return False, "User not found."
    con.execute("UPDATE user_credentials SET failed_attempts=0, locked_until=NULL WHERE user_id=?", (target_user_id,))
    con.commit()
    log(con, "ACCOUNT_UNLOCKED", target_user_id, u["username"], ip, f"by {admin['username']}")
    return True, f"{u['username']} unlocked."
