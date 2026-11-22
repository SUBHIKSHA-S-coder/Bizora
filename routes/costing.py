from datetime import date
from flask import Blueprint, render_template, request, redirect, url_for, g, abort
from services import security, costing as C, transactions as T
from services.db import read_only, business_write
from ._helpers import act

bp = Blueprint("costing", __name__, url_prefix="/costing")


@bp.route("/")
@security.permission_required("costing.view")
def index():
    con = read_only()
    months = C.months(con)
    month = request.args.get("month") or (months[0] if months else date.today().isoformat()[:7])
    if month not in months and months:
        month = months[0]
    sheet = C.cost_sheet(con, month)
    exp_rows, mfg, other = C.overheads(con, month)
    product = request.args.get("product") or (sheet["rows"][0]["product_id"] if sheet["rows"] else "P01")
    entries = con.execute("SELECT * FROM expenses WHERE month=? ORDER BY expense_date DESC, expense_id DESC", (month,)).fetchall()
    return render_template("costing/index.html", sheet=sheet, months=months, month=month, exp_rows=exp_rows, mfg=mfg, other=other,
                           entries=entries, categories=C.EXPENSE_CATEGORIES, product=product, trend=C.trend(con, product),
                           products=con.execute("SELECT product_id, product_name FROM products ORDER BY product_id").fetchall(),
                           today=date.today().isoformat())


@bp.route("/expenses", methods=["POST"])
@security.permission_required("costing.edit")
def add_expense():
    act(lambda: T.add_expense(business_write(), g.user, request.form), "Expense {r} recorded.")
    d = request.form.get("expense_date") or ""
    return redirect(url_for("costing.index", month=d[:7] if len(d) >= 7 else None))
