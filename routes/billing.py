from urllib.parse import quote
from flask import Blueprint, render_template, request, redirect, url_for, g, abort, Response, current_app
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from services.exports import amount_in_words, invoice_pdf
from services import security, transactions as T
from services.db import read_only, business_write
from ._helpers import act, can

bp = Blueprint("billing", __name__, url_prefix="/billing")
SHARE_DAYS = 7


def _signer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="invoice-share")


def share_link(invoice_no):
    """A link the customer can open without an account: signed, read-only, this one PDF, valid for 7 days."""
    return url_for("billing.shared_pdf", token=_signer().dumps(invoice_no), _external=True)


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
        if request.form.get("action") == "credit_note":
            act(lambda: T.cancel_invoice(business_write(), g.user, invoice_no, request.form.get("reason"), request.form.get("goods_returned") == "1"),
                "Credit note {r} issued - the invoice is cancelled, not deleted.")
        else:
            act(lambda: T.mark_delivered(business_write(), g.user, invoice_no), "Delivery confirmed.")
        return redirect(url_for("billing.invoice", invoice_no=invoice_no))
    items = con.execute("SELECT ii.*, p.product_name FROM invoice_items ii JOIN products p USING(product_id) WHERE invoice_no=? ORDER BY ii.id", (invoice_no,)).fetchall()
    return render_template("billing/invoice.html", inv=inv, items=items, co=con.execute("SELECT * FROM company").fetchone(),
                           disp=con.execute("SELECT * FROM dispatches WHERE invoice_no=?", (invoice_no,)).fetchone(),
                           pays=con.execute("SELECT * FROM customer_payments WHERE invoice_no=? ORDER BY receipt_date", (invoice_no,)).fetchall(),
                           words=amount_in_words(inv["invoice_total"]),
                           cn=con.execute("SELECT * FROM credit_notes WHERE invoice_no=?", (invoice_no,)).fetchone(), wa=_whatsapp(inv))


def _whatsapp(inv):
    link = share_link(inv["invoice_no"])
    text = (f"Tax invoice {inv['invoice_no']} dated {inv['invoice_date']}: ₹ {inv['invoice_total']:,} (incl. GST), due {inv['due_date']}. "
            f"PDF: {link}")
    phone = "".join(ch for ch in (inv["phone"] or "") if ch.isdigit())
    phone = ("91" + phone) if len(phone) == 10 else phone
    return dict(url=f"https://wa.me/{phone}?text={quote(text)}" if phone else f"https://wa.me/?text={quote(text)}", link=link,
                mail=f"mailto:?subject={quote('Invoice ' + inv['invoice_no'])}&body={quote(text)}")


@bp.route("/share/<token>")
def shared_pdf(token):
    """Public, signed link to one invoice PDF (no sign-in). Expires after 7 days; any change to the token is rejected."""
    try:
        invoice_no = _signer().loads(token, max_age=SHARE_DAYS * 86400)
    except SignatureExpired:
        abort(410)
    except BadSignature:
        abort(404)
    data = invoice_pdf(read_only(), invoice_no, "shared link")
    if data is None:
        abort(404)
    return Response(data, mimetype="application/pdf", headers={"Content-Disposition": f'inline; filename="{invoice_no.replace("/", "-")}.pdf"'})



@bp.route("/pdf/<path:invoice_no>")
@security.permission_required("billing.view")
def pdf(invoice_no):
    data = invoice_pdf(read_only(), invoice_no, g.user["username"])
    if data is None:
        abort(404)
    name = invoice_no.replace("/", "-") + ".pdf"
    return Response(data, mimetype="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"'})
