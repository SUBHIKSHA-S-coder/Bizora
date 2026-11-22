"""Phase 9 - Forecast screen: tested sales forecasts and material run-out predictions."""
from datetime import date
from flask import Blueprint, render_template, request, abort
from services import security, forecast as F
from services.db import read_only

bp = Blueprint("forecast", __name__, url_prefix="/forecast")


def _chart(title, weeks, history, f):
    labels = [w[0].strftime("%d-%b") for w in weeks] + [w[0].strftime("%d-%b") for w in f["weeks"]]
    n, h = len(weeks), len(f["weeks"])
    return dict(type="line", title=title, unit="packets", labels=labels,
                series=[dict(name="Actual", values=list(history) + [None] * h),
                        dict(name="Forecast", values=[None] * (n - 1) + [history[-1]] + list(f["point"]), style="dashed")],
                band=dict(low=[None] * n + list(f["low"]), high=[None] * n + list(f["high"])))


@bp.route("/")
@security.permission_required("forecast.view")
def index():
    con = read_only()
    inv = F.inventory_forecast(con, date.today())
    fc = inv["forecast"]
    prods = fc["products"]
    sel = request.args.get("product") or "ALL"
    if sel != "ALL" and sel not in prods:
        abort(404)
    data = fc["data"]
    charts = {}
    if fc["total"] and data["weeks"]:
        ok = [f for f in prods.values() if f["ok"]]
        if sel == "ALL":
            t = fc["total"]
            charts["forecast"] = _chart("All products - weekly packets ordered, then forecast with 80% range", data["weeks"], t["history"],
                                        dict(point=t["point"], low=t["low"], high=t["high"], weeks=ok[0]["weeks"]))
            tw = ok[0]["test_weeks"]
            charts["test"] = dict(type="line", title="The test: the last 4 known weeks, actual vs what the models predicted from the weeks before",
                                  unit="packets", labels=[w[0].strftime("%d-%b") for w in tw],
                                  series=[dict(name="Actual", values=t["test_actual"]), dict(name="BIZORA forecast (best model per product)", values=t["test_pred"], style="dashed"),
                                          dict(name="Repeat last week (naive)", values=[sum(f["tested"]["naive"]["pred"][i] for f in ok) for i in range(len(tw))])])
        elif prods[sel]["ok"]:
            f = prods[sel]
            charts["forecast"] = _chart(f"{f['product_name']} - weekly packets ordered, then forecast with 80% range", data["weeks"], f["history"], f)
            charts["test"] = dict(type="line", title="The test: last 4 known weeks, actual vs predicted from the weeks before", unit="packets",
                                  labels=[w[0].strftime("%d-%b") for w in f["test_weeks"]],
                                  series=[dict(name="Actual", values=f["test_actual"]), dict(name=f["model_name"] + " (chosen)", values=f["tested"][f["model"]]["pred"], style="dashed"),
                                          dict(name="Repeat last week (naive)", values=f["tested"]["naive"]["pred"])])
    alerts = [r for r in inv["rows"] if r["status"] != "OK"]
    return render_template("forecast/index.html", fc=fc, prods=prods, sel=sel, data=data, inv=inv, alerts=alerts, charts=charts, models=F.MODELS,
                           test_weeks=F.TEST_WEEKS, horizon=F.HORIZON)
