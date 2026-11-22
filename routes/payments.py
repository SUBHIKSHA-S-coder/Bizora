from flask import Blueprint, render_template, request, redirect, url_for, g, abort
from services import security, transactions as T
from services.db import read_only, business_write
from ._helpers import act

bp = Blueprint("payments", __name__, url_prefix="/payments")


@bp.route("/", methods=["GET", "POST"])
@security.permission_required("payments.view")
def index():
    if request.method == "POST":
        from ._helpers import can
        if not can("payments.edit"):
            abort(403)
        act(lambda: T.record_receipt(business_write(), g.user, request.form.get("invoice_no"), request.form.get("amount"),
                                     request.form.get("mode"), request.form.get("reference")), "Receipt {r} recorded.")
        return redirect(url_for("payments.index", q=request.form.get("q", "")))
    con, q = read_only(), request.args.get("q", "").strip()
    unpaid = con.execute("SELECT i.*, c.customer_name, c.city, CAST(julianday(date('now','localtime')) - julianday(i.due_date) AS INTEGER) AS days_overdue "
                         "FROM invoices i JOIN customers c USING(customer_id) WHERE i.balance_due > 0 AND (c.customer_name LIKE ? OR i.invoice_no LIKE ?) "
                         "ORDER BY i.due_date, i.invoice_no LIMIT 250", (f"%{q}%", f"%{q}%")).fetchall()
    receipts = con.execute("SELECT r.*, c.customer_name FROM customer_payments r JOIN customers c USING(customer_id) "
                           "ORDER BY r.receipt_date DESC, r.receipt_no DESC LIMIT 25").fetchall()
    payable = con.execute("SELECT p.*, s.supplier_name FROM purchase_orders p JOIN suppliers s USING(supplier_id) "
                          "WHERE p.status='Received' AND p.payment_status='Unpaid' ORDER BY p.due_date").fetchall()
    paid = con.execute("SELECT sp.*, s.supplier_name FROM supplier_payments sp JOIN suppliers s USING(supplier_id) "
                       "ORDER BY sp.payment_date DESC, sp.payment_no DESC LIMIT 15").fetchall()
    tot = con.execute("SELECT COALESCE(SUM(balance_due),0), COALESCE(SUM(CASE WHEN due_date < date('now','localtime') THEN balance_due END),0), "
                      "COUNT(*) FROM invoices WHERE balance_due > 0").fetchone()
    return render_template("payments/index.html", unpaid=unpaid, receipts=receipts, payable=payable, paid=paid, tot=tot, q=q, modes=T.PAY_MODES)
