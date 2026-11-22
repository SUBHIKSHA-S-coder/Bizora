"""Session handling, CSRF protection, security headers and the decorators every route uses."""
import secrets
from datetime import datetime
from functools import wraps
from urllib.parse import urlparse
from flask import session, request, g, redirect, url_for, abort, jsonify, flash, current_app
from . import permissions, auth_service
from .db import auth_write

PUBLIC_ENDPOINTS = {"auth.login", "static", "health"}


# ------------------------------------------------------------------ CSRF
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def check_csrf():
    """Every state-changing request (POST) must carry the session's CSRF token."""
    if request.method == "POST":
        sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
        if not sent or not secrets.compare_digest(sent, session.get("csrf", "")):
            abort(400, description="Your form has expired or is invalid. Reload the page and try again.")


# ------------------------------------------------------------------ session
def client_ip():
    return request.remote_addr or "unknown"


def start_session(user):
    session.clear()                      # new session id content on login: prevents session fixation
    session.permanent = True
    session["uid"] = user["user_id"]
    session["ver"] = user["session_version"]
    session["login_at"] = datetime.now().isoformat(timespec="seconds")
    session["seen"] = session["login_at"]
    csrf_token()


def end_session(event="LOGOUT", detail=None):
    u = g.get("user")
    if u:
        auth_service.log(auth_write(), event, u["user_id"], u["username"], client_ip(), detail)
    session.clear()


def load_user():
    """Runs before every request: validates the session against the database."""
    g.user = None
    uid = session.get("uid")
    if not uid:
        return
    user = auth_service.load_session_user(auth_write(), uid)
    if not user or not user["is_active"] or not user["is_enabled"] or user["session_version"] != session.get("ver"):
        g.user = user
        end_session("SESSION_REVOKED", "account disabled or password changed")
        g.user = None
        flash("Your session has ended. Please sign in again.", "warning")
        return
    idle = current_app.config["IDLE_TIMEOUT_MINUTES"]
    seen = datetime.fromisoformat(session.get("seen", "1970-01-01T00:00:00"))
    if (datetime.now() - seen).total_seconds() > idle * 60:
        g.user = user
        end_session("SESSION_EXPIRED", f"idle over {idle} min")
        g.user = None
        flash(f"Signed out after {idle} minutes of inactivity.", "warning")
        return
    if request.endpoint != "dashboard.api":          # background refresh does not count as activity
        session["seen"] = datetime.now().isoformat(timespec="seconds")
    g.user = user


def safe_next(target):
    """Only allow redirects to paths on this site (blocks open-redirect attacks)."""
    if not target:
        return None
    p = urlparse(target)
    if p.scheme or p.netloc or not target.startswith("/") or target.startswith("//"):
        return None
    return target


# ------------------------------------------------------------------ decorators
def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not g.get("user"):
            if request.path.startswith("/api/"):
                return jsonify(error="authentication required"), 401
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        if g.user["must_change_password"] and request.endpoint not in ("auth.change_password", "auth.logout"):
            flash("Please set a new password before continuing.", "warning")
            return redirect(url_for("auth.change_password"))
        return fn(*a, **kw)
    return wrapper


def permission_required(permission_or_fn):
    """@permission_required("orders.view") - checked on the server for every request.
    The permission may also be a function of the route's kwargs (e.g. per-module checks)."""
    def deco(fn):
        @wraps(fn)
        @login_required
        def wrapper(*a, **kw):
            perm = permission_or_fn(**kw) if callable(permission_or_fn) else permission_or_fn
            if not permissions.has(g.user["role"], perm):
                auth_service.log(auth_write(), "ACCESS_DENIED", g.user["user_id"], g.user["username"], client_ip(),
                                 f"{request.method} {request.path} needs {perm}")
                if request.path.startswith("/api/"):
                    return jsonify(error="forbidden"), 403
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco


# ------------------------------------------------------------------ headers
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("Content-Security-Policy",
                            "default-src 'self'; "
                            "script-src 'self' https://cdn.jsdelivr.net; "
                            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
                            "font-src 'self' https://cdn.jsdelivr.net https://fonts.gstatic.com; "
                            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; form-action 'self'")
    if g.get("user"):
        resp.headers["Cache-Control"] = "no-store"   # signed-in pages are not cached (back button after logout)
    return resp
