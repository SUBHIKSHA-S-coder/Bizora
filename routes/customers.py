from datetime import date
from flask import Blueprint, render_template, request, redirect, url_for, g, abort
from services import security, transactions as T
from services.db import read_only, business_write
from ._helpers import act, salesman_scope

bp = Blueprint("customers", __name__, url_prefix="/customers")


@bp.route("/")
@security.permission_required("customers.view")
def index():
    q, sm = request.args.get("q", "").strip(), salesman_scope()
    sql = ("SELECT c.*, s.name AS salesman, COALESCE((SELECT SUM(balance_due) FROM invoices i WHERE i.customer_id=c.customer_id),0) AS outstanding, "
           "COALESCE((SELECT SUM(balance_due) FROM invoices i WHERE i.customer_id=c.customer_id AND i.due_date < date('now','localtime')),0) AS overdue, "
           # customer-wise sales (NIT 4.1): taxable value invoiced this month and this financial year, credit notes netted off
           "COALESCE((SELECT SUM(taxable_value) FROM invoices i WHERE i.customer_id=c.customer_id AND substr(i.invoice_date,1,7)=strftime('%Y-%m','now','localtime')),0) "
           "- COALESCE((SELECT SUM(taxable_value) FROM credit_notes n WHERE n.customer_id=c.customer_id AND substr(n.cn_date,1,7)=strftime('%Y-%m','now','localtime')),0) AS sales_month, "
           "COALESCE((SELECT SUM(taxable_value) FROM invoices i WHERE i.customer_id=c.customer_id AND i.invoice_date >= ?),0) "
           "- COALESCE((SELECT SUM(taxable_value) FROM credit_notes n WHERE n.customer_id=c.customer_id AND n.cn_date >= ?),0) AS sales_fy "
           "FROM customers c JOIN salesmen s USING(salesman_id) WHERE (c.customer_name LIKE ? OR c.city LIKE ? OR c.customer_id LIKE ?)")
    today = date.today()
    fy_start = date(today.year if today.month >= 4 else today.year - 1, 4, 1).isoformat()
    args = [fy_start, fy_start] + [f"%{q}%"] * 3
    if sm:
        sql += " AND c.salesman_id=?"; args.append(sm)
    rows = read_only().execute(sql + " ORDER BY c.customer_id", args).fetchall()
    return render_template("customers/index.html", rows=rows, q=q)


def _form_ctx():
    return dict(salesmen=read_only().execute("SELECT * FROM salesmen ORDER BY salesman_id").fetchall(),
                states=list(T.STATE_CODES), types=T.CUSTOMER_TYPES, codes=T.STATE_CODES)


@bp.route("/new", methods=["GET", "POST"])
@security.permission_required("customers.edit")
def new():
    if request.method == "POST":
        cid, ok = act(lambda: T.save_customer(business_write(), g.user, request.form), "Customer {r} created.")
        if ok:
            return redirect(url_for("customers.detail", cid=cid))
    return render_template("customers/form.html", c=request.form if request.method == "POST" else None, cid=None, **_form_ctx())


@bp.route("/<cid>/edit", methods=["GET", "POST"])
@security.permission_required("customers.edit")
def edit(cid):
    c = read_only().execute("SELECT * FROM customers WHERE customer_id=?", (cid,)).fetchone()
    if not c:
        abort(404)
    if request.method == "POST":
        _, ok = act(lambda: T.save_customer(business_write(), g.user, request.form, cid), "Customer saved.")
        if ok:
            return redirect(url_for("customers.detail", cid=cid))
        c = request.form
    return render_template("customers/form.html", c=c, cid=cid, **_form_ctx())


@bp.route("/<cid>")
@security.permission_required("customers.view")
def detail(cid):
    con = read_only()
    c = con.execute("SELECT c.*, s.name AS salesman FROM customers c JOIN salesmen s USING(salesman_id) WHERE customer_id=?", (cid,)).fetchone()
    if not c:
        abort(404)
    if salesman_scope() and c["salesman_id"] != salesman_scope():
        abort(403)
    out, overdue = T.customer_exposure(con, cid)
    invoices = con.execute("SELECT * FROM invoices WHERE customer_id=? ORDER BY invoice_date DESC, invoice_no DESC LIMIT 40", (cid,)).fetchall()
    orders = con.execute("SELECT o.*, (SELECT SUM(line_amount) FROM sales_order_items i WHERE i.order_no=o.order_no) AS value FROM sales_orders o "
                         "WHERE customer_id=? ORDER BY order_date DESC, order_no DESC LIMIT 20", (cid,)).fetchall()
    return render_template("customers/detail.html", c=c, out=out, overdue=overdue, invoices=invoices, orders=orders)
