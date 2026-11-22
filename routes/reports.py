from flask import Blueprint, render_template, request, abort, g, Response
from services import security, reports as R, exports as X
from services.db import read_only

bp = Blueprint("reports", __name__, url_prefix="/reports")

MIME = {"csv": "text/csv; charset=utf-8", "pdf": "application/pdf",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
SCREEN_ROWS = 1000


def allowed():
    return {k: r for k, r in R.REPORTS.items() if R.allowed(g.user["role"], r)}


def _get(key):
    rep = R.REPORTS.get(key)
    if not rep:
        abort(404)
    if not R.allowed(g.user["role"], rep):
        abort(403)
    return rep


@bp.route("/")
@security.permission_required("reports.view")
def index():
    reps = allowed()
    groups = [(grp, [r for r in reps.values() if r["group"] == grp]) for grp in R.GROUPS]
    return render_template("reports/index.html", groups=[x for x in groups if x[1]], total=len(reps))


@bp.route("/<key>")
@security.permission_required("reports.view")
def view(key):
    _get(key)
    con = read_only()
    p = R.clean_params(con, request.args)
    res = R.run(con, key, p)
    return render_template("reports/view.html", res=res, rep=res["report"], p=p, shown=res["rows"][:SCREEN_ROWS], limit=SCREEN_ROWS,
                           period=R.period_label(res["report"], p), args={k: v for k, v in p.items()})


@bp.route("/<key>/export.<fmt>")
@security.permission_required("reports.view")
def export(key, fmt):
    _get(key)
    if fmt not in MIME:
        abort(404)
    con = read_only()
    p = R.clean_params(con, request.args)
    res = R.run(con, key, p)
    company = con.execute("SELECT company_name FROM company").fetchone()[0]
    data = {"csv": lambda: X.to_csv(res), "xlsx": lambda: X.to_xlsx([res], company, g.user["username"]),
            "pdf": lambda: X.to_pdf([res], company, g.user["username"])}[fmt]()
    return Response(data, mimetype=MIME[fmt], headers={"Content-Disposition": f'attachment; filename="{X.filename(key, p, fmt)}"'})
