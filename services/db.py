"""Database access.

Two kinds of connection, so business records cannot be changed by accident:
  * read_only()  - opens order_to_audit.db with SQLite's mode=ro. Used for the dashboard and every
                   business query in Phases 2-3. SQLite itself refuses any write on it.
  * auth_write() - read/write, used ONLY by services/auth_service.py for the two new tables
                   user_credentials and auth_audit_log. It never touches existing tables.
  * business_write() - Phase 4: read/write, used ONLY by services/transactions.py, where every
                   business operation is validated and recorded inside one locked transaction.
"""
import sqlite3
import urllib.parse
from flask import current_app, g


def _ro_uri(path):
    return "file:" + urllib.parse.quote(path.replace("\\", "/")) + "?mode=ro"


def open_read_only(path):
    con = sqlite3.connect(_ro_uri(path), uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA query_only = ON")   # belt and braces: no writes even if the URI were changed
    return con


def open_auth_write(path):
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def read_only():
    if "db_ro" not in g:
        g.db_ro = open_read_only(current_app.config["DATABASE"])
    return g.db_ro


def auth_write():
    if "db_auth" not in g:
        g.db_auth = open_auth_write(current_app.config["DATABASE"])
    return g.db_auth


def close(exc=None):
    for key in ("db_ro", "db_auth", "db_biz"):
        con = g.pop(key, None)
        if con is not None:
            con.close()


def table_exists(con, name):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def column_exists(con, table, column):
    return any(r[1] == column for r in con.execute(f"PRAGMA table_info({table})"))


def open_business_write(path):
    """Read/write connection used ONLY by services/transactions.py. Autocommit mode; every business
    operation runs inside an explicit BEGIN IMMEDIATE ... COMMIT (see transactions.tx)."""
    con = sqlite3.connect(path, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout = 30000")
    return con


def business_write():
    if "db_biz" not in g:
        g.db_biz = open_business_write(current_app.config["DATABASE"])
    return g.db_biz


# ------------------------------------------------------------------ AI assistant connection
ASSISTANT_PROTECTED = {"user_credentials", "auth_audit_log", "users", "assistant_messages", "assistant_conversations"}


def open_assistant(path):
    """Read-only connection with an SQLite authorizer: only SELECT / READ / functions are allowed, and the security
    tables cannot be read at all - even if a query somehow slipped past the assistant's own SQL validation."""
    con = open_read_only(path)
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, getattr(sqlite3, "SQLITE_RECURSIVE", 33)}

    def authorizer(action, arg1, arg2, dbname, source):
        if action == sqlite3.SQLITE_READ and (arg1 or "").lower() in ASSISTANT_PROTECTED:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY
    con.set_authorizer(authorizer)
    return con
