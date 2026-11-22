from flask import Blueprint, render_template, request, redirect, url_for, flash, g, current_app
from services import auth_service, security
from services.db import auth_write, read_only

bp = Blueprint("auth", __name__)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.get("user"):
        return redirect(url_for("dashboard.index"))
    if request.method == "POST":
        cfg = current_app.config
        res = auth_service.authenticate(auth_write(), request.form.get("username", ""), request.form.get("password", ""),
                                        security.client_ip(), cfg["MAX_FAILED_LOGINS"], cfg["LOCKOUT_MINUTES"])
        if res.ok:
            security.start_session(res.user)
            if res.must_change:
                flash("Your password was reset by the administrator. Please choose a new one.", "warning")
                return redirect(url_for("auth.change_password"))
            return redirect(security.safe_next(request.args.get("next")) or url_for("dashboard.index"))
        flash(res.message, "danger")
    demo = read_only().execute("SELECT username, full_name, role FROM users WHERE is_active=1 ORDER BY user_id").fetchall()
    return render_template("login.html", demo=demo, demo_password=current_app.config["DEMO_PASSWORD"])


@bp.route("/logout", methods=["POST"])
@security.login_required
def logout():
    security.end_session("LOGOUT")
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))


@bp.route("/account/password", methods=["GET", "POST"])
@security.login_required
def change_password():
    if request.method == "POST":
        if request.form.get("new") != request.form.get("confirm"):
            flash("New password and confirmation do not match.", "danger")
        else:
            ok, msg = auth_service.change_password(auth_write(), g.user["user_id"], request.form.get("current"),
                                                   request.form.get("new"), security.client_ip())
            flash(msg, "success" if ok else "danger")
            if ok:
                # keep THIS session valid after the version bump
                from flask import session
                session["ver"] = auth_service.load_session_user(auth_write(), g.user["user_id"])["session_version"]
                return redirect(url_for("dashboard.index"))
    return render_template("change_password.html")
