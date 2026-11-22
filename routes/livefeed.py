from flask import Blueprint, render_template, request, jsonify
from services import security, market as M
from services.db import read_only, table_exists

bp = Blueprint("livefeed", __name__)


@bp.route("/live-feed/")
@security.permission_required("livefeed.view")
def index():
    con = read_only()
    t = request.args.get("type", "")
    events, types = [], []
    if table_exists(con, "event_log"):
        events = con.execute("SELECT * FROM event_log WHERE (?='' OR event_type=?) ORDER BY id DESC LIMIT 150", (t, t)).fetchall()
        types = [r[0] for r in con.execute("SELECT DISTINCT event_type FROM event_log ORDER BY 1")]
    return render_template("livefeed/index.html", st=M.feed_status(con), events=events, types=types, t=t)


@bp.route("/api/live-feed")
@security.permission_required("livefeed.view")
def api():
    return jsonify(M.feed_status(read_only()))
