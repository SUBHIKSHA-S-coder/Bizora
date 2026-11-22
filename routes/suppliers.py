from flask import Blueprint, render_template, request, redirect, url_for, g, abort
from services import security, transactions as T
from services.db import read_only, business_write
from ._helpers import act

bp = Blueprint("suppliers", __name__, url_prefix="/suppliers")


@bp.route("/")
@security.permission_required("suppliers.view")
def index():
    rows = read_only().execute(
        "SELECT s.*, (SELECT COUNT(*) FROM purchase_orders p WHERE p.supplier_id=s.supplier_id) AS pos, "
        "(SELECT COALESCE(SUM(total_amount),0) FROM purchase_orders p WHERE p.supplier_id=s.supplier_id AND p.status='Received' AND p.payment_status='Unpaid') AS payable "
        "FROM suppliers s ORDER BY supplier_id").fetchall()
    return render_template("suppliers/index.html", rows=rows)


@bp.route("/new", methods=["GET", "POST"])
@bp.route("/<sid>/edit", methods=["GET", "POST"])
@security.permission_required("suppliers.edit")
def form(sid=None):
    s = read_only().execute("SELECT * FROM suppliers WHERE supplier_id=?", (sid,)).fetchone() if sid else None
    if sid and not s:
        abort(404)
    if request.method == "POST":
        _, ok = act(lambda: T.save_supplier(business_write(), g.user, request.form, sid), "Supplier {r} saved.")
        if ok:
            return redirect(url_for("suppliers.index"))
        s = request.form
    return render_template("suppliers/form.html", s=s, sid=sid, states=list(T.STATE_CODES))
