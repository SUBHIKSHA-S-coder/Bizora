from flask import Blueprint, render_template, request, redirect, url_for, g, abort
from services import security, transactions as T
from services.db import read_only, business_write
from ._helpers import act, can

bp = Blueprint("billing", __name__, url_prefix="/billing")


@bp.route("/")
@security.permission_required("billing.view")
def index():
    con = read_only(); fg = T.fg_balances(con)
    ready, waiting = [], []
    for o in con.execute("SELECT o.*, c.customer_name, c.city, c.state, c.customer_type, (SELECT SUM(line_amount) FROM sales_order_items i WHERE i.order_no=o.order_no) AS value "
                         "FROM sales_orders o JOIN customers c USING(customer_id) WHERE o.status='Pending Dispatch' ORDER BY o.order_date, o.order_no"):
        short = [f"{l['product_name']} ({fg.get(l['product_id'], 0)}/{l['qty_packets']})" for l in T.order_lines(con, o["order_no"])
                 if fg.get(l["product_id"], 0) < l["qty_packets"]]
        (waiting if short else ready).append(dict(o) | dict(short=", ".join(short)))
    invoices = con.execute("SELECT i.*, c.customer_name, d.dispatch_no, d.delivery_status FROM invoices i JOIN customers c USING(customer_id) "
                           "LEFT JOIN dispatches d USING(invoice_no) ORDER BY i.invoice_date DESC, i.invoice_no DESC LIMIT 60").fetchall()
    return render_template("billing/index.html", ready=ready, waiting=waiting, invoices=invoices)


@bp.route("/dispatch/<order_no>", methods=["POST"])
@security.permission_required("billing.edit")
def dispatch(order_no):
    ino, ok = act(lambda: T.invoice_and_dispatch(business_write(), g.user, order_no, request.form.get("vehicle_no"), request.form.get("driver_name")),
                  "Tax invoice {r} generated and goods dispatched.")
    return redirect(url_for("billing.invoice", invoice_no=ino) if ok else url_for("billing.index"))


@bp.route("/invoice/<path:invoice_no>", methods=["GET", "POST"])
@security.permission_required("billing.view")
def invoice(invoice_no):
    con = read_only()
    inv = con.execute("SELECT i.*, c.customer_name, c.gstin AS cgstin, c.city, c.state_code, c.phone FROM invoices i JOIN customers c USING(customer_id) "
                      "WHERE invoice_no=?", (invoice_no,)).fetchone()
    if not inv:
        abort(404)
    if request.method == "POST":
        if not can("billing.edit"):
            abort(403)
        act(lambda: T.mark_delivered(business_write(), g.user, invoice_no), "Delivery confirmed.")
        return redirect(url_for("billing.invoice", invoice_no=invoice_no))
    items = con.execute("SELECT ii.*, p.product_name FROM invoice_items ii JOIN products p USING(product_id) WHERE invoice_no=? ORDER BY ii.id", (invoice_no,)).fetchall()
    return render_template("billing/invoice.html", inv=inv, items=items, co=con.execute("SELECT * FROM company").fetchone(),
                           disp=con.execute("SELECT * FROM dispatches WHERE invoice_no=?", (invoice_no,)).fetchone(),
                           pays=con.execute("SELECT * FROM customer_payments WHERE invoice_no=? ORDER BY receipt_date", (invoice_no,)).fetchall(),
                           words=amount_in_words(inv["invoice_total"]))


def amount_in_words(n):
    """Indian numbering in words, e.g. 1,25,430 -> One Lakh Twenty Five Thousand Four Hundred Thirty Rupees Only."""
    ones = "Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen Fourteen Fifteen Sixteen Seventeen Eighteen Nineteen".split()
    tens = "_ _ Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()
    def two(x): return ones[x] if x < 20 else tens[x // 10] + ("" if x % 10 == 0 else " " + ones[x % 10])
    def three(x): return (ones[x // 100] + " Hundred" + (" " + two(x % 100) if x % 100 else "")) if x >= 100 else two(x)
    n = int(round(n)); parts = []
    for div, name in ((10000000, "Crore"), (100000, "Lakh"), (1000, "Thousand")):
        if n >= div:
            parts.append(three(n // div) + " " + name); n %= div
    if n or not parts:
        parts.append(three(n))
    return " ".join(parts) + " Rupees Only"
