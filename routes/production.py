from flask import Blueprint, render_template, request, redirect, url_for, g, abort
from services import security, transactions as T, permissions as P
from services.db import read_only, business_write
from ._helpers import act, can

bp = Blueprint("production", __name__, url_prefix="/production")
STATUS_SQL = "COALESCE(w.status, CASE WHEN b.actual_output_packets IS NULL THEN 'Planned' ELSE 'Completed' END)"


@bp.route("/")
@security.permission_required("production.view")
def index():
    status = request.args.get("status", "active")
    con = read_only()
    where = {"active": f"{STATUS_SQL} IN ('Planned','Materials Issued')", "all": "1=1"}.get(status, f"{STATUS_SQL} = ?")
    args = [] if status in ("active", "all") else [status]
    rows = con.execute(f"SELECT b.*, p.product_name, {STATUS_SQL} AS status, w.planned_at FROM production_batches b JOIN products p USING(product_id) "
                       f"LEFT JOIN production_workflow w USING(batch_no) WHERE {where} ORDER BY b.batch_no DESC LIMIT 200", args).fetchall()
    return render_template("production/index.html", rows=rows, status=status, plan=T.production_plan(con))


@bp.route("/plan", methods=["POST"])
@security.permission_required("production.edit")
def plan():
    act(lambda: T.plan_batches(business_write(), g.user, request.form.get("product_id"), request.form.get("batches"), request.form.get("shift")),
        "Planned {n} batch(es): {r}. The store keeper can now issue materials.")
    return redirect(url_for("production.index"))


@bp.route("/<batch_no>", methods=["GET", "POST"])
@security.permission_required("production.view")
def detail(batch_no):
    con = read_only()
    b = con.execute(f"SELECT b.*, p.product_name, p.net_weight_g, {STATUS_SQL} AS status, w.* FROM production_batches b JOIN products p USING(product_id) "
                    "LEFT JOIN production_workflow w USING(batch_no) WHERE b.batch_no=?", (batch_no,)).fetchone()
    if not b:
        abort(404)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "issue" and can(P.PRODUCTION_ISSUE):
            issues = {k[4:]: v for k, v in request.form.items() if k.startswith("qty_")}
            units = {k[5:]: v for k, v in request.form.items() if k.startswith("unit_")}
            act(lambda: T.issue_materials(business_write(), g.user, batch_no, issues, units), "Materials issued - raw material stock reduced.")
        elif action == "complete" and can("production.edit"):
            act(lambda: T.complete_batch(business_write(), g.user, batch_no, request.form.get("actual_output"), request.form.get("wastage_reason"),
                                         request.form.get("damaged_packaging"), request.form.get("cartons_used")),
                "Batch completed - finished goods stock increased, packaging consumed from the actual packing.")
        elif action == "overhead" and can(P.RUN_OVERHEAD):
            act(lambda: T.add_run_overhead(business_write(), g.user, batch_no, request.form.get("category"), request.form.get("amount"),
                                           request.form.get("note")), "Overhead added to the run - cost per packet updated.")
        elif action == "cancel" and can("production.edit"):
            act(lambda: T.cancel_batch(business_write(), g.user, batch_no), "Batch cancelled.")
        else:
            abort(403)
        return redirect(url_for("production.detail", batch_no=batch_no))
    h, req = T.material_requirement(con, b["product_id"], 1)
    cons = con.execute("SELECT c.*, m.rm_name, m.uom FROM production_material_consumption c JOIN raw_materials m USING(rm_id) WHERE batch_no=? ORDER BY c.id",
                       (batch_no,)).fetchall()
    trail = con.execute("SELECT * FROM app_audit_trail WHERE reference_no=? ORDER BY id", (batch_no,)).fetchall()
    ppc = con.execute("SELECT packets_per_carton FROM products WHERE product_id=?", (b["product_id"],)).fetchone()[0]
    overheads = con.execute("SELECT * FROM batch_overheads WHERE batch_no=? ORDER BY id", (batch_no,)).fetchall()
    cats = {r["rm_id"]: r["category"] for r in con.execute("SELECT rm_id, category FROM raw_materials")}
    return render_template("production/detail.html", b=b, req=req, cons=cons, trail=trail, reasons=T.WASTAGE_REASONS, ppc=ppc,
                           var=T.run_variance(con, batch_no), cost=T.run_cost(con, batch_no) if cons else None, overheads=overheads,
                           oh_cats=T.OVERHEAD_CATEGORIES, cats=cats, packaging=T.PACKAGING, entry_units=__import__("services.units", fromlist=["x"]).ENTRY_UNITS)
