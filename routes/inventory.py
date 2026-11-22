from flask import Blueprint, render_template, request, abort
from services import security, transactions as T
from services.db import read_only

bp = Blueprint("inventory", __name__, url_prefix="/inventory")


@bp.route("/")
@security.permission_required("inventory.view")
def index():
    con = read_only()
    bal, rates = T.rm_balances(con), T.rm_avg_rates(con)
    on_order = dict(con.execute("SELECT i.rm_id, SUM(i.ordered_qty) FROM purchase_order_items i JOIN purchase_orders p USING(po_no) "
                                "WHERE p.status='Ordered' GROUP BY i.rm_id").fetchall())
    rm = [dict(m) | dict(balance=bal.get(m["rm_id"], 0), rate=rates.get(m["rm_id"], m["std_rate"]), value=bal.get(m["rm_id"], 0) * rates.get(m["rm_id"], m["std_rate"]),
                         on_order=on_order.get(m["rm_id"], 0)) for m in con.execute("SELECT * FROM raw_materials ORDER BY rm_id")]
    fg, res = T.fg_balances(con), T.fg_reserved(con)
    wip = dict(con.execute("SELECT b.product_id, SUM(b.expected_output_packets) FROM production_batches b JOIN production_workflow w USING(batch_no) "
                           "WHERE w.status IN ('Planned','Materials Issued') GROUP BY b.product_id").fetchall())
    fgl = [dict(p) | dict(stock=fg.get(p["product_id"], 0), reserved=res.get(p["product_id"], 0), free=fg.get(p["product_id"], 0) - res.get(p["product_id"], 0),
                          wip=wip.get(p["product_id"], 0)) for p in con.execute("SELECT * FROM products ORDER BY product_id")]
    return render_template("inventory/index.html", rm=rm, fg=fgl, rm_value=sum(r["value"] for r in rm))


@bp.route("/ledger/<kind>/<item_id>")
@security.permission_required("inventory.view")
def ledger(kind, item_id):
    con = read_only()
    if kind == "rm":
        item = con.execute("SELECT rm_id AS id, rm_name AS name, uom FROM raw_materials WHERE rm_id=?", (item_id,)).fetchone()
        sql = "SELECT * FROM raw_material_stock_ledger WHERE rm_id=?"
    elif kind == "fg":
        item = con.execute("SELECT product_id AS id, product_name AS name, 'packets' AS uom FROM products WHERE product_id=?", (item_id,)).fetchone()
        sql = "SELECT * FROM finished_goods_stock_ledger WHERE product_id=?"
    else:
        abort(404)
    if not item:
        abort(404)
    ttype = request.args.get("type", "")
    args = [item_id]
    if ttype:
        sql += " AND txn_type=?"; args.append(ttype)
    rows = con.execute(sql + " ORDER BY id DESC LIMIT 500", args).fetchall()
    types = [r[0] for r in con.execute(("SELECT DISTINCT txn_type FROM raw_material_stock_ledger WHERE rm_id=?" if kind == "rm"
                                        else "SELECT DISTINCT txn_type FROM finished_goods_stock_ledger WHERE product_id=?"), (item_id,))]
    totals = con.execute(sql.replace("SELECT *", "SELECT COALESCE(SUM(qty_in),0), COALESCE(SUM(qty_out),0)"), args).fetchone()
    return render_template("inventory/ledger.html", item=item, rows=rows, kind=kind, types=types, ttype=ttype, totals=totals)
