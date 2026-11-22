from datetime import date
from flask import Blueprint, render_template, request, redirect, url_for, g, flash, current_app
from services import security, market as M, transactions as T, permissions as P
from services.db import read_only
from ._helpers import act

bp = Blueprint("market", __name__, url_prefix="/market")


def _db():
    return current_app.config["DATABASE"]


def _flags():
    return request.form.get("national") == "1", request.form.get("proxy") == "1"


@bp.route("/")
@security.permission_required("market.view")
def index():
    con = read_only()
    rm = request.args.get("rm") or "RM05"
    commodity = request.args.get("commodity", "")
    return render_template("market/index.html", s=M.summary(con), basis=M.ledger_vs_market(con), ref=M.product_reference_cost(con),
                           mapping=con.execute("SELECT c.*, m.rm_name, m.uom FROM commodity_mapping c JOIN raw_materials m USING(rm_id) ORDER BY rm_id").fetchall(),
                           records=M.recent_records(con, commodity), commodity=commodity,
                           commodities=[r[0] for r in con.execute("SELECT DISTINCT commodity FROM market_prices ORDER BY 1")],
                           invoices=con.execute("SELECT a.*, m.rm_name FROM actual_purchase_rates a JOIN raw_materials m USING(rm_id) "
                                                "ORDER BY a.invoice_date DESC, a.id DESC LIMIT 50").fetchall(),
                           rms=con.execute("SELECT rm_id, rm_name, uom FROM raw_materials ORDER BY rm_id").fetchall(),
                           rm=rm, hist=M.history(con, rm), source=__import__("live_prices").SOURCE_NAME, today=date.today().isoformat(),
                           fresh_days=M.FRESH_DAYS)


@bp.route("/fetch", methods=["POST"])
@security.permission_required("market.edit")
def fetch():
    national, proxy = _flags()
    try:
        added, _ = M.fetch(_db(), g.user, national, proxy, api=current_app.config.get("MARKET_API"))
        flash(f"Fetched real Agmarknet prices: {added} new records. Reference rates recomputed.", "success")
    except M.FetchError as e:
        flash(str(e), "danger")
    return redirect(url_for("market.index"))


@bp.route("/upload", methods=["POST"])
@security.permission_required("market.edit")
def upload():
    f = request.files.get("file")
    if not f or not f.filename:
        flash("Choose the CSV file to upload.", "danger")
        return redirect(url_for("market.index"))
    national, proxy = _flags()
    try:
        parsed, added = M.upload_csv(_db(), g.user, f, national, proxy)
        flash(f"Imported {parsed} price rows ({added} new). Reference rates recomputed.", "success")
    except M.FetchError as e:
        flash(str(e), "danger")
    return redirect(url_for("market.index"))


@bp.route("/recompute", methods=["POST"])
@security.permission_required("market.edit")
def recompute():
    national, proxy = _flags()
    res = M.recompute(_db(), g.user, national, proxy)
    flash(f"Reference rates recomputed: {sum(1 for r in res if r['status'] == 'AVAILABLE')} of {len(res)} materials have a real price.", "success")
    return redirect(url_for("market.index"))


@bp.route("/invoice-rates", methods=["POST"])
@security.permission_required("market.edit")
def invoice_rate():
    act(lambda: M.add_invoice_rate(_db(), g.user, request.form), "Genuine invoice rate recorded. It now takes priority over the market reference.")
    return redirect(url_for("market.index", rm=request.form.get("rm_id")))


@bp.route("/mapping/<rm_id>", methods=["POST"])
@security.permission_required(P.MARKET_MAPPING)
def mapping(rm_id):
    act(lambda: M.update_mapping(_db(), g.user, rm_id, request.form), "Mapping updated and reference rates recomputed.")
    return redirect(url_for("market.index"))
