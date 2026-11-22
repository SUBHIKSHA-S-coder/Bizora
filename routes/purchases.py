from datetime import date, timedelta
from flask import Blueprint, render_template, request, redirect, url_for, g, abort
from services import security, transactions as T, permissions as P
from services.db import read_only, business_write, table_exists
from ._helpers import act, can

bp = Blueprint("purchases", __name__, url_prefix="/purchases")


def reorder_suggestions(con):
    bal = T.rm_balances(con)
    on_order = dict(con.execute("SELECT i.rm_id, SUM(i.ordered_qty) FROM purchase_order_items i JOIN purchase_orders p USING(po_no) "
                                "WHERE p.status='Ordered' GROUP BY i.rm_id").fetchall())
    out = []
    for m in con.execute("SELECT m.*, s.supplier_name FROM raw_materials m JOIN suppliers s ON s.supplier_id=m.default_supplier_id ORDER BY m.rm_id"):
        b, oo = bal.get(m["rm_id"], 0), on_order.get(m["rm_id"], 0)
        if b + oo < m["reorder_level"]:
            out.append(dict(m) | dict(stock=b, on_order=oo))
    return out


@bp.route("/")
@security.permission_required("purchases.view")
def index():
    status = request.args.get("status", "open")
    where = {"open": "(p.status='Ordered' OR (p.status='Received' AND p.payment_status='Unpaid'))", "all": "1=1"}.get(status, "1=1")
    con = read_only()
    rows = con.execute("SELECT p.*, s.supplier_name FROM purchase_orders p JOIN suppliers s USING(supplier_id) "
                       f"WHERE {where} ORDER BY p.po_date DESC, p.po_no DESC LIMIT 300").fetchall()
    return render_template("purchases/index.html", rows=rows, status=status, reorder=reorder_suggestions(con))


@bp.route("/new", methods=["GET", "POST"])
@security.permission_required("purchases.edit")
def new():
    con = read_only()
    if request.method == "POST":
        lines = list(zip(request.form.getlist("rm_id"), request.form.getlist("qty"), request.form.getlist("rate")))
        po, ok = act(lambda: T.create_po(business_write(), g.user, request.form.get("supplier_id"), lines, request.form.get("expected_date")),
                     "Purchase order {r} created.")
        if ok:
            return redirect(url_for("purchases.detail", po_no=po))
    ref = {}
    if table_exists(con, "rm_reference_prices"):   # real Agmarknet reference (only if live_prices.py has been run)
        ref = {r[0]: (r[1], r[2]) for r in con.execute("SELECT rm_id, ref_rate_per_uom, price_date FROM rm_reference_prices r WHERE status='AVAILABLE' "
                                                       "AND id = (SELECT MAX(id) FROM rm_reference_prices r2 WHERE r2.rm_id=r.rm_id)")}
    rms = con.execute("SELECT m.*, s.supplier_name FROM raw_materials m JOIN suppliers s ON s.supplier_id=m.default_supplier_id ORDER BY m.rm_id").fetchall()
    return render_template("purchases/form.html", suppliers=con.execute("SELECT * FROM suppliers ORDER BY supplier_name").fetchall(), rms=rms,
                           bal=T.rm_balances(con), rates=T.rm_avg_rates(con), ref=ref, pre_supplier=request.args.get("supplier", request.form.get("supplier_id")),
                           pre_rm=request.args.get("rm"), form=request.form, default_date=(date.today() + timedelta(days=3)).isoformat(), today=date.today().isoformat())


@bp.route("/<po_no>", methods=["GET", "POST"])
@security.permission_required("purchases.view")
def detail(po_no):
    con = read_only()
    po = con.execute("SELECT p.*, s.supplier_name, s.gstin, s.city FROM purchase_orders p JOIN suppliers s USING(supplier_id) WHERE po_no=?", (po_no,)).fetchone()
    if not po:
        abort(404)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "receive" and can(P.PURCHASE_RECEIVE):
            act(lambda: T.receive_po(business_write(), g.user, po_no, request.form.get("supplier_invoice_no")), "Goods received - raw material stock updated.")
        elif action == "pay" and can(P.SUPPLIER_PAY):
            act(lambda: T.pay_supplier(business_write(), g.user, po_no, request.form.get("mode"), request.form.get("reference")), "Supplier payment {r} recorded.")
        else:
            abort(403)
        return redirect(url_for("purchases.detail", po_no=po_no))
    items = con.execute("SELECT i.*, m.rm_name FROM purchase_order_items i JOIN raw_materials m USING(rm_id) WHERE po_no=? ORDER BY i.id", (po_no,)).fetchall()
    pay = con.execute("SELECT * FROM supplier_payments WHERE po_no=?", (po_no,)).fetchone()
    trail = con.execute("SELECT * FROM app_audit_trail WHERE reference_no IN (?, ?) ORDER BY id", (po_no, pay["payment_no"] if pay else "")).fetchall()
    return render_template("purchases/detail.html", po=po, items=items, pay=pay, trail=trail, modes=T.PAY_MODES)
