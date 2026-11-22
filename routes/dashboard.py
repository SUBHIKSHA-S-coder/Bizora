from flask import Blueprint, render_template, request, jsonify, g, current_app
from services import security, permissions, dashboard_service
from services.db import read_only

bp = Blueprint("dashboard", __name__)


def _args():
    return request.args.get("start"), request.args.get("end")


@bp.route("/dashboard")
@security.login_required
def index():
    start, end = _args()
    data = dashboard_service.build(read_only(), g.user, start, end)
    from datetime import date, timedelta
    latest = date.fromisoformat(data["period"]["latest_data_date"])
    presets = [(f"Last {n} days", (latest - timedelta(days=n - 1)).isoformat(), latest.isoformat()) for n in (7, 30, 90)]
    owner = dashboard_service.owner_summary(read_only()) if permissions.has(g.user["role"], permissions.DASH_OWNER) else None
    return render_template("dashboard.html", d=data, refresh=current_app.config["DASHBOARD_REFRESH_SECONDS"], presets=presets, owner=owner)


@bp.route("/api/dashboard")
@security.login_required
def api():
    """Same data as the page, filtered by the caller's role on the server."""
    start, end = _args()
    return jsonify(dashboard_service.build(read_only(), g.user, start, end))
