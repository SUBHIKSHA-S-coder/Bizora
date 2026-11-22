from flask import Blueprint, render_template, request, redirect, url_for, flash, g
from services import security, permissions, auth_service
from services.db import auth_write

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.route("/users", methods=["GET", "POST"])
@security.permission_required(permissions.ADMIN_USERS)
def users():
    con = auth_write()
    if request.method == "POST":
        uid, action, ip = request.form.get("user_id"), request.form.get("action"), security.client_ip()
        if action == "reset":
            ok, msg = auth_service.admin_reset_password(con, g.user, uid, request.form.get("temp_password"), ip)
        elif action in ("enable", "disable"):
            ok, msg = auth_service.admin_set_enabled(con, g.user, uid, action == "enable", ip)
        elif action == "unlock":
            ok, msg = auth_service.admin_unlock(con, g.user, uid, ip)
        else:
            ok, msg = False, "Unknown action."
        flash(msg, "success" if ok else "danger")
        return redirect(url_for("admin.users"))
    rows = con.execute("SELECT u.*, c.is_enabled, c.failed_attempts, c.locked_until, c.last_login_at, c.must_change_password, "
                       "c.password_changed_at, substr(c.password_hash, 1, instr(c.password_hash, '$') - 1) AS hash_method "
                       "FROM users u JOIN user_credentials c USING(user_id) ORDER BY u.user_id").fetchall()
    return render_template("admin/users.html", rows=rows, now_iso=auth_service.iso(auth_service.now()),
                           matrix=permissions.ROLE_PERMISSIONS, roles=permissions.ROLES, modules=permissions.MODULES)


@bp.route("/security-log")
@security.permission_required(permissions.ADMIN_SECURITY_LOG)
def security_log():
    ev = request.args.get("event", "")
    rows = auth_write().execute("SELECT * FROM auth_audit_log WHERE (? = '' OR event = ?) ORDER BY id DESC LIMIT 300", (ev, ev)).fetchall()
    events = [r[0] for r in auth_write().execute("SELECT DISTINCT event FROM auth_audit_log ORDER BY event")]
    return render_template("admin/security_log.html", rows=rows, events=events, ev=ev)


@bp.route("/transactions")
@security.permission_required(permissions.ADMIN_SECURITY_LOG)
def audit_trail():
    from services.db import read_only
    con = read_only()
    module, user = request.args.get("module", ""), request.args.get("user", "")
    rows = con.execute("SELECT * FROM app_audit_trail WHERE (?='' OR module=?) AND (?='' OR username=?) ORDER BY id DESC LIMIT 300",
                       (module, module, user, user)).fetchall()
    modules = [r[0] for r in con.execute("SELECT DISTINCT module FROM app_audit_trail ORDER BY module")]
    users = [r[0] for r in con.execute("SELECT DISTINCT username FROM app_audit_trail ORDER BY username")]
    return render_template("admin/audit_trail.html", rows=rows, modules=modules, users=users, module=module, user_f=user)
