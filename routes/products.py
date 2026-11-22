from flask import Blueprint, render_template, request, redirect, url_for, g, abort
from services import security, transactions as T
from services.db import read_only, business_write
from ._helpers import act, can

bp = Blueprint("products", __name__, url_prefix="/products")


@bp.route("/")
@security.permission_required("bom.view")
def index():
    con = read_only(); fg = T.fg_balances(con); res = T.fg_reserved(con)
    rows = [dict(p) | dict(stock=fg.get(p["product_id"], 0), reserved=res.get(p["product_id"], 0)) for p in con.execute(
        "SELECT p.*, h.bom_id, h.version, h.batch_output_packets, h.batch_output_kg, (SELECT COUNT(*) FROM bom_lines l WHERE l.bom_id=h.bom_id) AS lines "
        "FROM products p LEFT JOIN bom_header h ON h.product_id=p.product_id AND h.is_active=1 ORDER BY p.product_id")]
    return render_template("products/index.html", rows=rows)


@bp.route("/<pid>", methods=["GET", "POST"])
@security.permission_required("bom.view")
def detail(pid):
    con = read_only()
    p = con.execute("SELECT * FROM products WHERE product_id=?", (pid,)).fetchone()
    if not p:
        abort(404)
    if request.method == "POST":
        if not can("bom.edit"):
            abort(403)
        _, ok = act(lambda: T.update_product_commercials(business_write(), g.user, pid, request.form), "Product updated.")
        return redirect(url_for("products.detail", pid=pid))
    try:
        batches = max(1, min(50, int(request.args.get("batches", 1))))
    except ValueError:
        batches = 1
    h, req = T.material_requirement(con, pid, batches)
    std_cost = sum(r["cost_per_batch"] for r in req)
    history = con.execute("SELECT * FROM app_audit_trail WHERE reference_no=? ORDER BY id DESC LIMIT 10", (pid,)).fetchall()
    return render_template("products/detail.html", p=p, h=h, req=req, batches=batches, std_cost=std_cost,
                           fg=T.fg_balance(con, pid), reserved=T.fg_reserved(con).get(pid, 0), history=history)
