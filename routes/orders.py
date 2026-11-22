from flask import Blueprint, render_template, request, redirect, url_for, g, abort, jsonify
from services import security, transactions as T, permissions as P
from services.db import read_only, business_write
from ._helpers import act, can, salesman_scope

bp = Blueprint("orders", __name__, url_prefix="/orders")
api_bp = Blueprint("orders_api", __name__)         # JSON API at /api/orders (401/403 answered as JSON)
FILTERS = [("open", "Open"), ("Pending Verification", "To verify"), ("Pending Dispatch", "To dispatch"), ("Dispatched", "Dispatched"),
           ("Rejected", "Rejected"), ("Cancelled", "Cancelled"), ("all", "All")]


@bp.route("/")
@security.permission_required("orders.view")
def index():
    status, q, sm = request.args.get("status", "open"), request.args.get("q", "").strip(), salesman_scope()
    where, args = {"open": ("o.status IN ('Pending Verification','Pending Dispatch')", []), "all": ("1=1", [])}.get(status, ("o.status=?", [status]))
    scope, sargs = (" AND o.salesman_id=?", [sm]) if sm else ("", [])
    con = read_only()
    rows = con.execute("SELECT o.*, c.customer_name, c.city, s.name AS salesman, (SELECT SUM(line_amount) FROM sales_order_items i WHERE i.order_no=o.order_no) AS value "
                       "FROM sales_orders o JOIN customers c USING(customer_id) JOIN salesmen s ON s.salesman_id=o.salesman_id "
                       f"WHERE {where}{scope} AND (o.order_no LIKE ? OR c.customer_name LIKE ?) ORDER BY o.order_date DESC, o.order_time DESC, o.order_no DESC LIMIT 300",
                       args + sargs + [f"%{q}%"] * 2).fetchall()
    counts = dict(con.execute(f"SELECT o.status, COUNT(*) FROM sales_orders o WHERE 1=1{scope} GROUP BY o.status", sargs).fetchall())
    counts["open"] = counts.get("Pending Verification", 0) + counts.get("Pending Dispatch", 0)
    counts["all"] = sum(v for k, v in counts.items() if k != "open")
    return render_template("orders/index.html", rows=rows, status=status, q=q, counts=counts, filters=FILTERS)


@bp.route("/new", methods=["GET", "POST"])
@security.permission_required("orders.edit")
def new():
    con, sm = read_only(), salesman_scope()
    if request.method == "POST":
        pids, qtys, units = request.form.getlist("product_id"), request.form.getlist("cartons"), request.form.getlist("unit")
        if len(units) != len(pids):
            units = ["cartons"] * len(pids)                 # older form / API clients: whole cartons
        lines = list(zip(pids, qtys, units))
        ono, ok = act(lambda: T.create_order(business_write(), g.user, request.form.get("customer_id"), lines, request.form.get("channel")),
                      "Order {r} created and sent for verification.")
        if ok:
            return redirect(url_for("orders.detail", order_no=ono))
    customers = con.execute("SELECT * FROM customers" + (" WHERE salesman_id=?" if sm else "") + " ORDER BY customer_name", [sm] if sm else []).fetchall()
    products = con.execute("SELECT * FROM products ORDER BY product_id").fetchall()
    fg, res = T.fg_balances(con), T.fg_reserved(con)
    return render_template("orders/form.html", customers=customers, products=products, fg=fg, res=res, channels=T.CHANNELS,
                           sel=request.form if request.method == "POST" else {})


@api_bp.route("/api/orders", methods=["POST"], endpoint="create")
@security.permission_required("orders.edit")
def api_create():
    """JSON order entry used by the mobile page, including orders saved while offline (client_ref makes retries safe)."""
    from services.transactions import BusinessError
    d = request.get_json(silent=True) or {}
    lines = [(str(l.get("product_id", "")), str(l.get("qty", "")), str(l.get("unit", "packets"))) for l in (d.get("lines") or []) if isinstance(l, dict)]
    channel = d.get("channel") if d.get("channel") in T.CHANNELS else "Mobile App"
    try:
        ono = T.create_order(business_write(), g.user, d.get("customer_id"), lines, channel, client_ref=d.get("client_ref"),
                             queued_at=str(d["queued_at"])[:16] if d.get("queued_at") else None)
    except BusinessError as e:
        return jsonify(error=str(e)), 400
    return jsonify(order_no=ono, url=url_for("orders.detail", order_no=ono))


@bp.route("/<order_no>", methods=["GET", "POST"])
@security.permission_required("orders.view")
def detail(order_no):
    con = read_only()
    o = con.execute("SELECT order_no, salesman_id FROM sales_orders WHERE order_no=?", (order_no,)).fetchone()
    if not o:
        abort(404)
    if salesman_scope() and o["salesman_id"] != salesman_scope():
        abort(403)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "verify" and can(P.ORDER_VERIFY):
            act(lambda: T.verify_order(business_write(), g.user, order_no), "Order verified. It now reserves stock and appears in billing when stock is ready.")
        elif action == "edit" and can(P.ORDER_VERIFY):
            changes = {}
            for k, v in request.form.items():
                if k.startswith("qty_"):
                    iid = int(k[4:])
                    changes[iid] = (v, request.form.get(f"rate_{iid}"))
            act(lambda: T.edit_order(business_write(), g.user, order_no, changes), "Order corrected - the change is in the audit trail.")
        elif action == "reject" and can(P.ORDER_VERIFY):
            act(lambda: T.reject_order(business_write(), g.user, order_no, request.form.get("reason")), "Order rejected - the salesman sees the reason.")
        elif action == "cancel" and (can(P.ORDER_VERIFY) or can(P.ORDER_CANCEL_OWN)):
            act(lambda: T.cancel_order(business_write(), g.user, order_no, request.form.get("reason"), own_only=not can(P.ORDER_VERIFY)), "Order cancelled.")
        else:
            abort(403)
        return redirect(url_for("orders.detail", order_no=order_no))
    chk = T.order_check(con, order_no)
    inv = con.execute("SELECT * FROM invoices WHERE order_no=?", (order_no,)).fetchone()
    disp = con.execute("SELECT * FROM dispatches WHERE order_no=?", (order_no,)).fetchone()
    refs = [order_no] + ([inv["invoice_no"]] if inv else [])
    trail = con.execute(f"SELECT * FROM app_audit_trail WHERE reference_no IN ({','.join('?' * len(refs))}) ORDER BY id", refs).fetchall()
    pays = con.execute("SELECT * FROM customer_payments WHERE invoice_no=? ORDER BY receipt_date", (inv["invoice_no"],)).fetchall() if inv else []
    tax = T.tax_preview(con, order_no) if not inv else None
    return render_template("orders/detail.html", c=chk, inv=inv, disp=disp, trail=trail, pays=pays, tax=tax, sm_status=T.SALESMAN_STATUS)
