from flask import Blueprint, render_template, request, redirect, url_for, abort, g, Response
from services import security, reports as R, exports as X, transactions as T
from services.db import read_only, business_write
from services.permissions import AUDIT_APPROVE as T_APPROVE
from ._helpers import act, can
from .reports import MIME

bp = Blueprint("audit", __name__, url_prefix="/audit")


def _months(con):
    return [r[0] for r in con.execute("SELECT DISTINCT m FROM (SELECT substr(invoice_date,1,7) m FROM invoices UNION "
                                      "SELECT substr(production_date,1,7) FROM production_batches WHERE actual_output_packets IS NOT NULL) "
                                      "WHERE m IS NOT NULL ORDER BY m DESC")]


def _month(con):
    months = _months(con)
    m = request.args.get("month")
    return (m if m in months else (months[0] if months else R.latest_month(con))), months


@bp.route("/")
@security.permission_required("audit.view")
def index():
    con = read_only()
    month, months = _month(con)
    start, end = R.month_range(month)
    p = dict(start=start, end=end, month=month, asof=end)
    run = lambda k: R.run(con, k, p) if R.allowed(g.user["role"], R.REPORTS[k]) else None
    sec = {k: run(k) for k in ("bom_variance", "wastage_by_product", "production_yield", "rm_stock_variance", "fg_stock_variance",
                               "purchase_vs_market", "cost_sheet", "gst_summary", "customer_ageing", "overdue_invoices")}
    pending = T.unposted_counts(con)
    posted = con.execute("SELECT s.*, COALESCE(m.rm_name, p.product_name) AS name FROM stock_adjustments s LEFT JOIN raw_materials m ON m.rm_id=s.item_id "
                         "LEFT JOIN products p ON p.product_id=s.item_id ORDER BY s.id DESC LIMIT 20").fetchall()
    return render_template("audit/index.html", month=month, months=months, s=R.audit_summary(con, start, end), sec=sec, p=p,
                           pending=pending, posted=posted, approve=can(T_APPROVE))


@bp.route("/adjustments/<int:count_id>", methods=["POST"])
@security.permission_required(T_APPROVE)
def approve(count_id):
    act(lambda: T.post_adjustment(business_write(), g.user, count_id), "Stock adjustment {r} posted to the ledger.")
    return redirect(url_for("audit.index", month=request.form.get("month") or None) + "#adjustments")


@bp.route("/pack/<month>.<fmt>")
@security.permission_required("audit.view")
def pack(month, fmt):
    con = read_only()
    if fmt not in ("xlsx", "pdf") or month not in _months(con):
        abort(404)
    data = X.audit_pack(con, month, g.user["username"], fmt)
    return Response(data, mimetype=MIME[fmt], headers={"Content-Disposition": f'attachment; filename="audit_pack_{month}.{fmt}"'})
