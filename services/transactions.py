"""Phase 4 business transactions - the ONLY code that writes business data.

Rules
* Each operation runs inside one BEGIN IMMEDIATE transaction: either every affected table is updated
  (orders, ledgers, invoices, balances, audit trail) or, if any rule fails, nothing is written.
* Existing tables are never altered. Extra workflow data lives in new tables:
    production_workflow  - Planned -> Materials Issued -> Completed / Cancelled for app-created batches
    app_audit_trail      - who did what, when, with before/after values
    stock_adjustments    - approved stock-count differences posted to the ledgers (Phase 6)
    app_settings         - variance tolerance, distributor discount (Phase 10)
    batch_overheads      - labour / power / gas recorded against a production run (Phase 10)
    production_run_extras- damaged packaging and cartons used, recorded with the output (Phase 10)
    credit_notes         - posted invoices are cancelled by a credit note, never deleted (Phase 10)
    offline_order_refs   - de-duplicates orders sent again by a phone after being offline (Phase 10)
* Stock balances are always taken from the latest ledger row inside the lock, so the app and
  live_feed.py never overwrite each other's movements.
"""
import json
import math
from decimal import Decimal
from contextlib import contextmanager
from datetime import date, datetime, timedelta

from . import money as M, units as U

COMPANY_STATE = "Tamil Nadu"
DISTRIBUTOR_DISCOUNT_PCT = 2.0
STATE_CODES = {"Tamil Nadu": "33", "Kerala": "32", "Karnataka": "29", "Andhra Pradesh": "37", "Puducherry": "34"}
CUSTOMER_TYPES = ["Distributor", "Retailer", "Retailer (Unregistered)"]
CHANNELS = ["Mobile App", "WhatsApp (entered by admin)", "Phone call (entered by admin)"]
PAY_MODES = ["UPI", "NEFT", "Cheque", "Cash"]
WASTAGE_REASONS = ["Normal breakage", "Normal frying loss", "Under-weight packets rejected", "Sealing rejects",
                   "Oil over-heated, burnt batch", "Power cut during frying", "Dough moisture high - breakage"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS production_workflow (
    batch_no     TEXT PRIMARY KEY REFERENCES production_batches(batch_no),
    status       TEXT NOT NULL CHECK (status IN ('Planned','Materials Issued','Completed','Cancelled')),
    planned_by   TEXT, planned_at   TEXT,
    issued_by    TEXT, issued_at    TEXT,
    completed_by TEXT, completed_at TEXT,
    cancelled_by TEXT, cancelled_at TEXT
);
CREATE TABLE IF NOT EXISTS app_audit_trail (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    event_time   TEXT NOT NULL,
    user_id      TEXT, username TEXT, role TEXT,
    action       TEXT NOT NULL,
    module       TEXT NOT NULL,
    reference_no TEXT,
    amount       REAL,
    detail       TEXT,
    before_json  TEXT,
    after_json   TEXT
);
CREATE INDEX IF NOT EXISTS ix_app_audit_ref ON app_audit_trail (reference_no);
CREATE INDEX IF NOT EXISTS ix_app_audit_time ON app_audit_trail (event_time);

-- Phase 6: an approved stock-count difference posted to the ledger. One posting per count line, ever.
CREATE TABLE IF NOT EXISTS stock_adjustments (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    adjustment_ref TEXT NOT NULL UNIQUE,
    count_id       INTEGER NOT NULL UNIQUE REFERENCES monthly_stock_audit(id),
    item_type      TEXT NOT NULL CHECK (item_type IN ('Raw Material','Finished Good')),
    item_id        TEXT NOT NULL,
    qty            REAL NOT NULL,          -- signed: negative = shortage written off
    rate           REAL NOT NULL,          -- weighted-average cost (RM) / average material cost per packet (FG)
    value          REAL NOT NULL,
    txn_date       TEXT NOT NULL,
    reason         TEXT,
    counted_by     TEXT,
    approved_by    TEXT NOT NULL,
    posted_at      TEXT NOT NULL
);

-- Phase 10 (NIT benchmark compliance)
CREATE TABLE IF NOT EXISTS app_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS batch_overheads (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_no    TEXT NOT NULL REFERENCES production_batches(batch_no),
    category    TEXT NOT NULL CHECK (category IN ('Labour','Power/Gas','Other')),
    amount      REAL NOT NULL CHECK (amount > 0),
    note        TEXT,
    recorded_by TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS production_run_extras (
    batch_no          TEXT PRIMARY KEY REFERENCES production_batches(batch_no),
    damaged_packaging INTEGER NOT NULL DEFAULT 0,   -- e.g. pouches torn while filling (consumed, not in a good packet)
    cartons_used      INTEGER,
    loose_packets     INTEGER
);
CREATE TABLE IF NOT EXISTS credit_notes (
    cn_no          TEXT PRIMARY KEY,
    cn_date        TEXT NOT NULL,
    invoice_no     TEXT NOT NULL UNIQUE REFERENCES invoices(invoice_no),
    customer_id    TEXT NOT NULL,
    reason         TEXT NOT NULL,
    taxable_value  REAL NOT NULL, cgst REAL NOT NULL, sgst REAL NOT NULL, igst REAL NOT NULL, total REAL NOT NULL,
    goods_returned INTEGER NOT NULL,
    created_by     TEXT NOT NULL,
    created_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS offline_order_refs (
    client_ref  TEXT PRIMARY KEY,
    order_no    TEXT NOT NULL,
    user_id     TEXT NOT NULL,
    received_at TEXT NOT NULL
);
"""

DEFAULT_SETTINGS = {"variance_tolerance_pct": "3", "distributor_discount_pct": str(DISTRIBUTOR_DISCOUNT_PCT)}
OVERHEAD_CATEGORIES = ["Labour", "Power/Gas", "Other"]
PACKAGING = "Packing Material"


def setting(con, key):
    try:
        r = con.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    except Exception:                                   # table not created yet (very old database)
        r = None
    return float(r[0] if r else DEFAULT_SETTINGS[key])


class BusinessError(Exception):
    """A business rule was broken. The message is shown to the user; nothing was saved."""


def r2(x): return round((x or 0) + 1e-9, 2)
def r3(x): return round((x or 0) + 1e-9, 3)
def now_str(): return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
def today(): return date.today().isoformat()


def fy(d):
    d = date.fromisoformat(d) if isinstance(d, str) else d
    y = d.year if d.month >= 4 else d.year - 1
    return f"{y % 100:02d}-{(y + 1) % 100:02d}"


def init(con):
    con.executescript(SCHEMA)


@contextmanager
def tx(con):
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise


# --------------------------------------------------------------------------- low-level helpers
def _cols(con, table):
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}


def insert(con, table, row):
    """Insert using only columns that exist. If live_feed.py has added its optional columns
    (created_at, rate_source) they are filled too, so the feed can read app-created rows."""
    cols = _cols(con, table)
    row = dict(row)
    if "created_at" in cols and "created_at" not in row:
        row["created_at"] = now_str()
    row = {k: v for k, v in row.items() if k in cols}
    con.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))


def audit(con, user, action, module, ref, amount=None, detail="", before=None, after=None):
    con.execute("INSERT INTO app_audit_trail (event_time, user_id, username, role, action, module, reference_no, amount, detail, "
                "before_json, after_json) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (now_str(), user["user_id"], user["username"], user["role"], action, module, ref, amount, detail,
                 json.dumps(before, default=str) if before else None, json.dumps(after, default=str) if after else None))


def _max_suffix(con, sql):
    m = 0
    for (v,) in con.execute(sql):
        try:
            m = max(m, int(str(v).replace("/", "-").split("-")[-1]))
        except (TypeError, ValueError):
            pass
    return m


def next_no(con, kind, on_date=None):
    spec = {"SO": ("SELECT order_no FROM sales_orders", "SO-{:05d}"),
            "PB": ("SELECT batch_no FROM production_batches", "PB-{:05d}"),
            "INV": (f"SELECT invoice_no FROM invoices WHERE invoice_no LIKE 'INV/{fy(on_date or today())}/%'", "INV/" + fy(on_date or today()) + "/{:05d}"),
            "CN": (f"SELECT cn_no FROM credit_notes WHERE cn_no LIKE 'CN/{fy(on_date or today())}/%'", "CN/" + fy(on_date or today()) + "/{:04d}"),
            "DC": ("SELECT dispatch_no FROM dispatches", "DC-{:05d}"),
            "RCPT": ("SELECT receipt_no FROM customer_payments", "RCPT-{:05d}"),
            "PO": ("SELECT po_no FROM purchase_orders", "PO-{:04d}"),
            "SP": ("SELECT payment_no FROM supplier_payments", "SP-{:04d}")}
    if kind in ("C", "V"):
        table, col, fmt = ("customers", "customer_id", "C{:03d}") if kind == "C" else ("suppliers", "supplier_id", "V{:02d}")
        n = max([int(r[0][1:]) for r in con.execute(f"SELECT {col} FROM {table}") if r[0][1:].isdigit()] or [0]) + 1
        return fmt.format(n)
    sql, fmt = spec[kind]
    return fmt.format(_max_suffix(con, sql) + 1)


def _num(v, what, integer=False, allow_zero=False):
    try:
        x = int(v) if integer else float(v)
    except (TypeError, ValueError):
        raise BusinessError(f"{what} must be a number.")
    if x < 0 or (x == 0 and not allow_zero):
        raise BusinessError(f"{what} must be more than zero.")
    return x


# --------------------------------------------------------------------------- stock (read helpers, also used by screens)
def rm_balance(con, rm_id):
    r = con.execute("SELECT balance_qty FROM raw_material_stock_ledger WHERE rm_id=? ORDER BY id DESC LIMIT 1", (rm_id,)).fetchone()
    return r[0] if r else 0.0


def fg_balance(con, product_id):
    r = con.execute("SELECT balance_qty FROM finished_goods_stock_ledger WHERE product_id=? ORDER BY id DESC LIMIT 1", (product_id,)).fetchone()
    return r[0] if r else 0


def rm_balances(con):
    return dict(con.execute("SELECT rm_id, balance_qty FROM raw_material_stock_ledger WHERE id IN "
                            "(SELECT MAX(id) FROM raw_material_stock_ledger GROUP BY rm_id)").fetchall())


def fg_balances(con):
    return dict(con.execute("SELECT product_id, balance_qty FROM finished_goods_stock_ledger WHERE id IN "
                            "(SELECT MAX(id) FROM finished_goods_stock_ledger GROUP BY product_id)").fetchall())


def fg_reserved(con, exclude_order=None):
    return dict(con.execute("SELECT i.product_id, SUM(i.qty_packets) FROM sales_order_items i JOIN sales_orders o USING(order_no) "
                            "WHERE o.status='Pending Dispatch' AND o.order_no <> ? GROUP BY i.product_id", (exclude_order or "",)).fetchall())


def rm_avg_rates(con):
    """Weighted-average cost per raw material, replayed from the ledger (receipts change the average)."""
    rates = dict(con.execute("SELECT rm_id, std_rate FROM raw_materials").fetchall())
    for rm, qin, qout, rate, bal in con.execute("SELECT rm_id, qty_in, qty_out, rate, balance_qty FROM raw_material_stock_ledger ORDER BY id"):
        if qin and qin > 0 and bal and bal > 0:
            before = bal - qin + (qout or 0)
            rates[rm] = (max(before, 0) * rates.get(rm, rate) + qin * rate) / bal
    return rates


def _post_rm(con, d, rm_id, txn_type, ref, qty_in, qty_out, rate):
    bal = r3(rm_balance(con, rm_id) + qty_in - qty_out)
    if bal < -1e-6:
        raise BusinessError(f"Stock of {rm_id} would become negative.")
    insert(con, "raw_material_stock_ledger", dict(txn_date=d, rm_id=rm_id, txn_type=txn_type, reference_no=ref,
                                                  qty_in=r3(qty_in), qty_out=r3(qty_out), rate=r2(rate), balance_qty=bal))
    return bal


def _post_fg(con, d, product_id, txn_type, ref, qty_in, qty_out):
    bal = fg_balance(con, product_id) + int(qty_in) - int(qty_out)
    if bal < 0:
        raise BusinessError(f"Finished stock of {product_id} would become negative.")
    insert(con, "finished_goods_stock_ledger", dict(txn_date=d, product_id=product_id, txn_type=txn_type, reference_no=ref,
                                                    qty_in=int(qty_in), qty_out=int(qty_out), balance_qty=int(bal)))
    return bal


# =========================================================================== 1. customers & suppliers
def save_customer(con, user, data, customer_id=None):
    name = (data.get("customer_name") or "").strip()
    if not name or not (data.get("city") or "").strip():
        raise BusinessError("Customer name and city are required.")
    if data.get("customer_type") not in CUSTOMER_TYPES:
        raise BusinessError("Choose a customer type.")
    if data.get("state") not in STATE_CODES:
        raise BusinessError("Choose a state.")
    if not con.execute("SELECT 1 FROM salesmen WHERE salesman_id=?", (data.get("salesman_id"),)).fetchone():
        raise BusinessError("Choose a salesman.")
    gstin = (data.get("gstin") or "").strip().upper()
    if data["customer_type"] == "Retailer (Unregistered)":
        gstin = ""
    elif not gstin:
        raise BusinessError("GSTIN is required for registered customers (choose 'Retailer (Unregistered)' otherwise).")
    if gstin and (len(gstin) != 15 or not gstin[:2].isdigit()):
        raise BusinessError("GSTIN must be 15 characters starting with the 2-digit state code.")
    if gstin and gstin[:2] != STATE_CODES[data["state"]]:
        raise BusinessError(f"GSTIN state code {gstin[:2]} does not match {data['state']} ({STATE_CODES[data['state']]}).")
    vals = dict(customer_name=name, customer_type=data["customer_type"], gstin=gstin, phone=(data.get("phone") or "").strip(),
                city=data["city"].strip(), state=data["state"], state_code=STATE_CODES[data["state"]], salesman_id=data["salesman_id"],
                credit_days=_num(data.get("credit_days") or 0, "Credit days", integer=True, allow_zero=True),
                credit_limit=_num(data.get("credit_limit") or 0, "Credit limit", allow_zero=True))
    dup = con.execute("SELECT customer_id FROM customers WHERE lower(customer_name)=lower(?) AND customer_id<>?", (name, customer_id or "")).fetchone()
    if dup:
        raise BusinessError(f"A customer with this name already exists ({dup[0]}).")
    with tx(con):
        if customer_id:
            before = con.execute("SELECT * FROM customers WHERE customer_id=?", (customer_id,)).fetchone()
            if not before:
                raise BusinessError("Customer not found.")
            con.execute(f"UPDATE customers SET {', '.join(k + '=?' for k in vals)} WHERE customer_id=?", list(vals.values()) + [customer_id])
            changed = {k: v for k, v in vals.items() if before[k] != v}
            audit(con, user, "CUSTOMER_UPDATED", "Customers", customer_id, None, name,
                  {k: before[k] for k in changed}, changed)
        else:
            customer_id = next_no(con, "C")
            insert(con, "customers", dict(vals, customer_id=customer_id, payment_behaviour=None))
            audit(con, user, "CUSTOMER_CREATED", "Customers", customer_id, None, name, None, vals)
    return customer_id


def save_supplier(con, user, data, supplier_id=None):
    name = (data.get("supplier_name") or "").strip()
    if not name:
        raise BusinessError("Supplier name is required.")
    state = data.get("state") or COMPANY_STATE
    if state not in STATE_CODES:
        raise BusinessError("Choose a state.")
    gstin = (data.get("gstin") or "").strip().upper()
    if gstin and (len(gstin) != 15 or gstin[:2] != STATE_CODES[state]):
        raise BusinessError("GSTIN must be 15 characters and start with the supplier's state code (or be blank if unregistered).")
    vals = dict(supplier_name=name, gstin=gstin, city=(data.get("city") or "").strip(), state=state,
                supplies=(data.get("supplies") or "").strip(),
                credit_days=_num(data.get("credit_days") or 0, "Credit days", integer=True, allow_zero=True))
    with tx(con):
        if supplier_id:
            before = con.execute("SELECT * FROM suppliers WHERE supplier_id=?", (supplier_id,)).fetchone()
            if not before:
                raise BusinessError("Supplier not found.")
            con.execute(f"UPDATE suppliers SET {', '.join(k + '=?' for k in vals)} WHERE supplier_id=?", list(vals.values()) + [supplier_id])
            changed = {k: v for k, v in vals.items() if before[k] != v}
            audit(con, user, "SUPPLIER_UPDATED", "Suppliers", supplier_id, None, name, {k: before[k] for k in changed}, changed)
        else:
            supplier_id = next_no(con, "V")
            insert(con, "suppliers", dict(vals, supplier_id=supplier_id))
            audit(con, user, "SUPPLIER_CREATED", "Suppliers", supplier_id, None, name, None, vals)
    return supplier_id


# =========================================================================== 2. product master & BOM
def update_product_commercials(con, user, product_id, data):
    """Admin may change selling rate, MRP and safety stock. Recipe (BOM) changes are not allowed here."""
    p = con.execute("SELECT * FROM products WHERE product_id=?", (product_id,)).fetchone()
    if not p:
        raise BusinessError("Product not found.")
    rate = _num(data.get("selling_rate"), "Selling rate")
    mrp = _num(data.get("mrp"), "MRP")
    safety = _num(data.get("safety_stock"), "Safety stock", integer=True, allow_zero=True)
    if rate * (1 + p["gst_rate"] / 100) > mrp:
        raise BusinessError(f"Selling rate plus {p['gst_rate']:g}% GST (₹ {rate * (1 + p['gst_rate'] / 100):.2f}) cannot exceed the MRP.")
    new = dict(selling_rate=r2(rate), mrp=r2(mrp), safety_stock=safety)
    with tx(con):
        con.execute("UPDATE products SET selling_rate=?, mrp=?, safety_stock=? WHERE product_id=?", (new["selling_rate"], new["mrp"], safety, product_id))
        changed = {k: v for k, v in new.items() if p[k] != v}
        audit(con, user, "PRODUCT_UPDATED", "Products", product_id, None, p["product_name"], {k: p[k] for k in changed}, changed)


def bom_for(con, product_id):
    h = con.execute("SELECT * FROM bom_header WHERE product_id=? AND is_active=1", (product_id,)).fetchone()
    if not h:
        raise BusinessError("This product has no active bill of materials.")
    lines = con.execute("SELECT l.*, m.category, m.std_rate FROM bom_lines l JOIN raw_materials m USING(rm_id) WHERE bom_id=? ORDER BY l.bom_line_id",
                        (h["bom_id"],)).fetchall()
    return h, lines


def material_requirement(con, product_id, batches):
    h, lines = bom_for(con, product_id)
    bal, rates = rm_balances(con), rm_avg_rates(con)
    out = []
    for l in lines:
        need = r3(l["qty_per_batch"] * batches)
        out.append(dict(rm_id=l["rm_id"], rm_name=l["rm_name"], uom=l["uom"], per_batch=l["qty_per_batch"], per_packet=l["qty_per_packet"],
                        required=need, in_stock=r3(bal.get(l["rm_id"], 0)), shortfall=r3(max(0, need - bal.get(l["rm_id"], 0))),
                        rate=r2(rates.get(l["rm_id"], l["std_rate"])), cost_per_batch=r2(l["qty_per_batch"] * rates.get(l["rm_id"], l["std_rate"]))))
    return h, out


# =========================================================================== 3. sales orders
def order_lines(con, order_no):
    return con.execute("SELECT i.*, p.product_name, p.packets_per_carton, p.gst_rate, p.hsn_code FROM sales_order_items i "
                       "JOIN products p USING(product_id) WHERE order_no=? ORDER BY i.id", (order_no,)).fetchall()


def create_order(con, user, customer_id, lines, channel, client_ref=None, queued_at=None):
    """lines: [(product_id, qty)] in cartons, or [(product_id, qty, 'packets'|'cartons')].
    Salesmen can order only for customers in their territory. client_ref (from a phone that was offline) makes the
    call idempotent: sending the same order twice returns the first order number."""
    if client_ref:
        ref = str(client_ref)[:64]
        r = con.execute("SELECT order_no FROM offline_order_refs WHERE client_ref=?", (ref,)).fetchone()
        if r:
            return r[0]
    cust = con.execute("SELECT * FROM customers WHERE customer_id=?", (customer_id,)).fetchone()
    if not cust:
        raise BusinessError("Select a customer.")
    if user.get("salesman_id") and user["role"] == "Salesman" and cust["salesman_id"] != user["salesman_id"]:
        raise BusinessError("This customer belongs to another salesman's territory.")
    if channel not in CHANNELS:
        raise BusinessError("Choose how the order was received.")
    clean = {}
    for line in lines:
        pid, qty, unit = (tuple(line) + ("cartons",))[:3]
        if pid and str(qty).strip() not in ("", "0"):
            p = con.execute("SELECT packets_per_carton FROM products WHERE product_id=?", (pid,)).fetchone()
            if not p:
                raise BusinessError(f"Unknown product {pid}.")
            try:
                n = U.packets(str(qty).strip(), unit or "cartons", p[0])
            except (U.UnitError, ArithmeticError, ValueError) as e:
                raise BusinessError(f"Quantity for {pid}: {e}.")
            clean[pid] = clean.get(pid, 0) + n
    if not clean:
        raise BusinessError("Enter a quantity for at least one product.")
    with tx(con):
        ono, now = next_no(con, "SO"), datetime.now()
        insert(con, "sales_orders", dict(order_no=ono, order_date=now.date().isoformat(), order_time=now.strftime("%H:%M"),
                                         customer_id=customer_id, salesman_id=cust["salesman_id"], channel=channel,
                                         status="Pending Verification", verified_by=None, verified_date=None, remarks="", invoice_no=""))
        total, items = Decimal(0), []
        for pid, qty in clean.items():
            p = con.execute("SELECT * FROM products WHERE product_id=?", (pid,)).fetchone()
            amt = M.line_taxable(qty, p["selling_rate"]); total += amt
            insert(con, "sales_order_items", dict(order_no=ono, product_id=pid, qty_packets=qty, rate=p["selling_rate"], line_amount=M.f(amt)))
            items.append(dict(product_id=pid, packets=qty, cartons=U.packets_text(qty, p["packets_per_carton"]), rate=p["selling_rate"]))
        audit(con, user, "ORDER_CREATED", "Sales", ono, M.f(total), f"{cust['customer_name']} via {channel}" + (f" (taken offline on the phone at {queued_at}, synced later)" if queued_at else ""),
              None, dict(items=items))
        if client_ref:
            con.execute("INSERT INTO offline_order_refs (client_ref, order_no, user_id, received_at) VALUES (?,?,?,?)",
                        (str(client_ref)[:64], ono, user["user_id"], now_str()))
    return ono


def edit_order(con, user, order_no, changes):
    """Admin corrects quantity (packets) or price of lines before approving. changes = {item_id: (qty_packets, rate)}."""
    with tx(con):
        o = con.execute("SELECT status FROM sales_orders WHERE order_no=?", (order_no,)).fetchone()
        if not o or o["status"] != "Pending Verification":
            raise BusinessError("Only orders awaiting verification can be edited.")
        before, after = [], []
        for it in con.execute("SELECT i.*, p.product_name FROM sales_order_items i JOIN products p USING(product_id) WHERE order_no=?", (order_no,)).fetchall():
            if it["id"] not in changes:
                continue
            q, rate = changes[it["id"]]
            q = _num(q, f"Packets of {it['product_name']}", integer=True)
            rate = _num(rate, f"Price of {it['product_name']}")
            if q == it["qty_packets"] and abs(rate - it["rate"]) < 1e-9:
                continue
            amt = M.line_taxable(q, rate)
            con.execute("UPDATE sales_order_items SET qty_packets=?, rate=?, line_amount=? WHERE id=?", (q, rate, M.f(amt), it["id"]))
            before.append(dict(product=it["product_name"], packets=it["qty_packets"], rate=it["rate"]))
            after.append(dict(product=it["product_name"], packets=q, rate=rate))
        if not after:
            raise BusinessError("Nothing was changed.")
        audit(con, user, "ORDER_EDITED", "Sales", order_no, None, "; ".join(f"{a['product']}: {b['packets']}→{a['packets']} pkts @ ₹{b['rate']}→₹{a['rate']}"
                                                                         for b, a in zip(before, after)), dict(lines=before), dict(lines=after))


def reject_order(con, user, order_no, reason):
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise BusinessError("Give a reason for rejecting the order - the salesman will see it.")
    with tx(con):
        o = con.execute("SELECT status FROM sales_orders WHERE order_no=?", (order_no,)).fetchone()
        if not o or o["status"] != "Pending Verification":
            raise BusinessError("Only orders awaiting verification can be rejected.")
        con.execute("UPDATE sales_orders SET status='Rejected', remarks=? WHERE order_no=?", (reason[:200], order_no))
        audit(con, user, "ORDER_REJECTED", "Sales", order_no, None, reason[:200], dict(status="Pending Verification"), dict(status="Rejected"))


SALESMAN_STATUS = {"Pending Verification": "Submitted", "Pending Dispatch": "Approved", "Dispatched": "Invoiced & dispatched",
                   "Rejected": "Rejected", "Cancelled": "Cancelled"}


def customer_exposure(con, customer_id):
    r = con.execute("SELECT COALESCE(SUM(balance_due),0), COALESCE(SUM(CASE WHEN due_date < ? THEN balance_due END),0) "
                    "FROM invoices WHERE customer_id=? AND balance_due > 0", (today(), customer_id)).fetchone()
    return r[0], r[1]


def order_check(con, order_no):
    """What the admin sees before verifying: stock per line (after other verified orders) and credit position."""
    o = con.execute("SELECT o.*, c.customer_name, c.city, c.state, c.customer_type, c.credit_limit, c.credit_days, c.gstin, s.name salesman "
                    "FROM sales_orders o JOIN customers c USING(customer_id) JOIN salesmen s ON s.salesman_id=o.salesman_id "
                    "WHERE order_no=?", (order_no,)).fetchone()
    if not o:
        return None
    fg, reserved = fg_balances(con), fg_reserved(con, exclude_order=order_no)
    lines, value = [], 0
    for l in order_lines(con, order_no):
        free = fg.get(l["product_id"], 0) - reserved.get(l["product_id"], 0)
        lines.append(dict(l) | dict(in_stock=fg.get(l["product_id"], 0), reserved=reserved.get(l["product_id"], 0), free=free,
                                    cartons=l["qty_packets"] // l["packets_per_carton"],
                                    shortfall=max(0, l["qty_packets"] - max(free, 0)),
                                    can_dispatch_now=fg.get(l["product_id"], 0) >= l["qty_packets"]))
        value += l["line_amount"]
    outstanding, overdue = customer_exposure(con, o["customer_id"])
    est = value * (1 - (DISTRIBUTOR_DISCOUNT_PCT / 100 if o["customer_type"] == "Distributor" else 0)) * 1.05
    if (o["credit_limit"] or 0) > 0:
        ok = outstanding + est <= o["credit_limit"] and overdue == 0
        note = f"Outstanding ₹ {outstanding:,.0f} + this order ≈ ₹ {est:,.0f} against limit ₹ {o['credit_limit']:,.0f}" + (f"; ₹ {overdue:,.0f} overdue" if overdue else "")
    else:
        ok = outstanding == 0
        note = "Cash customer (no credit)" + ("" if ok else f" with ₹ {outstanding:,.0f} unpaid")
    return dict(order=dict(o), lines=lines, value=r2(value), estimated_invoice=r2(est), outstanding=outstanding, overdue=overdue,
                credit_ok=ok, credit_note=note, all_free=all(l["shortfall"] == 0 for l in lines),
                dispatchable=all(l["can_dispatch_now"] for l in lines))


def verify_order(con, user, order_no):
    with tx(con):
        o = con.execute("SELECT status FROM sales_orders WHERE order_no=?", (order_no,)).fetchone()
        if not o or o["status"] != "Pending Verification":
            raise BusinessError("Only orders awaiting verification can be verified.")
        con.execute("UPDATE sales_orders SET status='Pending Dispatch', verified_by=?, verified_date=? WHERE order_no=?",
                    (user["user_id"], today(), order_no))
        audit(con, user, "ORDER_VERIFIED", "Sales", order_no, None, "Verified - stock reserved for dispatch",
              dict(status="Pending Verification"), dict(status="Pending Dispatch"))


def cancel_order(con, user, order_no, reason, own_only=False):
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise BusinessError("Give a reason for cancelling.")
    with tx(con):
        o = con.execute("SELECT status, salesman_id FROM sales_orders WHERE order_no=?", (order_no,)).fetchone()
        if not o or o["status"] not in ("Pending Verification", "Pending Dispatch"):
            raise BusinessError("Dispatched or already cancelled orders cannot be cancelled.")
        if own_only and (o["salesman_id"] != user.get("salesman_id") or o["status"] != "Pending Verification"):
            raise BusinessError("Salesmen can cancel only their own orders that are still awaiting verification.")
        con.execute("UPDATE sales_orders SET status='Cancelled', remarks=? WHERE order_no=?", (reason[:200], order_no))
        audit(con, user, "ORDER_CANCELLED", "Sales", order_no, None, reason[:200], dict(status=o["status"]), dict(status="Cancelled"))


# =========================================================================== 4. purchase orders & goods receipt
def create_po(con, user, supplier_id, lines, expected_date):
    """lines: [(rm_id, qty, rate)] - rate is the supplier's quoted rate."""
    sup = con.execute("SELECT * FROM suppliers WHERE supplier_id=?", (supplier_id,)).fetchone()
    if not sup:
        raise BusinessError("Select a supplier.")
    clean = []
    for rm, q, rate in lines:
        if not rm or (not str(q).strip() and not str(rate).strip()):
            continue
        m = con.execute("SELECT * FROM raw_materials WHERE rm_id=?", (rm,)).fetchone()
        if not m:
            raise BusinessError(f"Unknown material {rm}.")
        clean.append((m, _num(q, f"Quantity of {m['rm_name']}"), _num(rate, f"Rate of {m['rm_name']}")))
    if not clean:
        raise BusinessError("Enter quantity and rate for at least one material.")
    try:
        exp = date.fromisoformat(expected_date) if expected_date else date.today() + timedelta(days=3)
    except ValueError:
        raise BusinessError("Expected delivery date is not valid.")
    if exp < date.today():
        raise BusinessError("Expected delivery date cannot be in the past.")
    with tx(con):
        po = next_no(con, "PO")
        insert(con, "purchase_orders", dict(po_no=po, po_date=today(), supplier_id=supplier_id, supplier_invoice_no="", expected_date=exp.isoformat(),
                                            grn_date=None, status="Ordered", taxable_value=0, cgst=0, sgst=0, total_amount=0,
                                            itc_eligible="Yes" if sup["gstin"] else "No (unregistered supplier)",
                                            due_date=(exp + timedelta(days=sup["credit_days"] or 0)).isoformat(), payment_status="Unpaid"))
        tot = tax = 0
        for m, q, rate in clean:
            taxable = r2(q * rate); gt = r2(taxable * m["gst_rate"] / 100)
            insert(con, "purchase_order_items", dict(po_no=po, rm_id=m["rm_id"], ordered_qty=r3(q), received_qty=0, received_date=None, uom=m["uom"],
                                                     rate=r2(rate), taxable_value=taxable, gst_rate=m["gst_rate"], cgst=r2(gt / 2), sgst=r2(gt / 2),
                                                     line_total=r2(taxable + gt), rate_source="ENTERED (supplier quote)"))
            tot += taxable; tax += gt
        total = round(tot + tax)
        con.execute("UPDATE purchase_orders SET taxable_value=?, cgst=?, sgst=?, total_amount=? WHERE po_no=?", (r2(tot), r2(tax / 2), r2(tax / 2), total, po))
        audit(con, user, "PO_CREATED", "Purchase", po, total, f"{sup['supplier_name']}: {len(clean)} item(s)", None,
              dict(items=[dict(rm_id=m["rm_id"], qty=q, rate=rate) for m, q, rate in clean]))
    return po


def receive_po(con, user, po_no, supplier_invoice_no):
    inv = (supplier_invoice_no or "").strip()
    if not inv:
        raise BusinessError("Enter the supplier's invoice number from the delivery note.")
    with tx(con):
        po = con.execute("SELECT * FROM purchase_orders WHERE po_no=?", (po_no,)).fetchone()
        if not po or po["status"] != "Ordered":
            raise BusinessError("Only open purchase orders can be received.")
        d = today(); lines = []
        for it in con.execute("SELECT * FROM purchase_order_items WHERE po_no=?", (po_no,)).fetchall():
            bal = _post_rm(con, d, it["rm_id"], "PURCHASE", po_no, it["ordered_qty"], 0, it["rate"])
            con.execute("UPDATE purchase_order_items SET received_qty=?, received_date=? WHERE id=?", (it["ordered_qty"], d, it["id"]))
            lines.append(dict(rm_id=it["rm_id"], qty=it["ordered_qty"], new_balance=bal))
        con.execute("UPDATE purchase_orders SET status='Received', grn_date=?, supplier_invoice_no=? WHERE po_no=?", (d, inv[:40], po_no))
        audit(con, user, "GOODS_RECEIVED", "Stores", po_no, po["total_amount"], f"GRN against supplier invoice {inv[:40]}",
              dict(status="Ordered"), dict(status="Received", lines=lines))


# =========================================================================== 5-6. production: plan, material issue, completion
def batch_status(con, batch_no):
    w = con.execute("SELECT status FROM production_workflow WHERE batch_no=?", (batch_no,)).fetchone()
    if w:
        return w[0]
    b = con.execute("SELECT actual_output_packets FROM production_batches WHERE batch_no=?", (batch_no,)).fetchone()
    return None if not b else ("Completed" if b[0] is not None else "Planned")


def production_plan(con):
    """Demand from open orders + safety stock - finished stock - batches already in progress."""
    fg = fg_balances(con)
    demand = dict(con.execute("SELECT i.product_id, SUM(i.qty_packets) FROM sales_order_items i JOIN sales_orders o USING(order_no) "
                              "WHERE o.status IN ('Pending Dispatch','Pending Verification') GROUP BY i.product_id").fetchall())
    wip = dict(con.execute("SELECT b.product_id, SUM(b.expected_output_packets) FROM production_batches b JOIN production_workflow w USING(batch_no) "
                           "WHERE w.status IN ('Planned','Materials Issued') GROUP BY b.product_id").fetchall())
    plan = []
    for p in con.execute("SELECT p.*, h.batch_output_packets FROM products p JOIN bom_header h USING(product_id) WHERE h.is_active=1 ORDER BY p.product_id"):
        need = demand.get(p["product_id"], 0) + p["safety_stock"] - fg.get(p["product_id"], 0) - wip.get(p["product_id"], 0)
        plan.append(dict(product_id=p["product_id"], product_name=p["product_name"], open_demand=demand.get(p["product_id"], 0),
                         safety_stock=p["safety_stock"], in_stock=fg.get(p["product_id"], 0), in_production=wip.get(p["product_id"], 0),
                         net_requirement=max(need, 0), batch_size=p["batch_output_packets"],
                         suggested_batches=math.ceil(need / p["batch_output_packets"]) if need > 0 else 0))
    return plan


def plan_batches(con, user, product_id, count, shift):
    count = _num(count, "Number of batches", integer=True)
    if count > 10:
        raise BusinessError("Plan at most 10 batches at a time.")
    if shift not in ("Day", "Night"):
        raise BusinessError("Choose a shift.")
    h, lines = bom_for(con, product_id)
    p = con.execute("SELECT product_name FROM products WHERE product_id=?", (product_id,)).fetchone()
    made = []
    with tx(con):
        for _ in range(count):
            bno = next_no(con, "PB")
            insert(con, "production_batches", dict(batch_no=bno, production_date=today(), product_id=product_id, bom_id=h["bom_id"], shift=shift,
                                                   supervisor=user["full_name"], expected_output_packets=h["batch_output_packets"],
                                                   actual_output_packets=None, wastage_packets=None, wastage_kg=None, yield_pct=None,
                                                   wastage_reason=None, material_cost=None, material_cost_per_packet=None, qc_status="Pending",
                                                   labour_hours=None))
            con.execute("INSERT INTO production_workflow (batch_no, status, planned_by, planned_at) VALUES (?,?,?,?)",
                        (bno, "Planned", user["user_id"], now_str()))
            audit(con, user, "BATCH_PLANNED", "Production", bno, None, f"{p['product_name']}: {h['batch_output_packets']} packets, {shift} shift")
            made.append(bno)
    return made


def issue_materials(con, user, batch_no, issues, units=None):
    """Issue materials for a planned batch. issues = {rm_id: quantity actually issued}, units = {rm_id: unit typed}.
    Packaging (pouches, cartons) left blank is issued when output is recorded - from the actual packets packed."""
    with tx(con):
        if batch_status(con, batch_no) != "Planned":
            raise BusinessError("Materials can be issued only to a batch in 'Planned' status.")
        b = con.execute("SELECT * FROM production_batches WHERE batch_no=?", (batch_no,)).fetchone()
        h, lines = bom_for(con, b["product_id"])
        rates, bal, qty = rm_avg_rates(con), rm_balances(con), {}
        deferred = []
        for l in lines:
            raw = issues.get(l["rm_id"], l["qty_per_batch"])
            if str(raw).strip() == "" and l["category"] == PACKAGING:
                deferred.append(l["rm_id"]); continue
            q = _num(raw, f"Issued quantity of {l['rm_name']}")
            try:
                q = U.to_stock_unit(q, (units or {}).get(l["rm_id"]) or l["uom"], l["uom"])
            except U.UnitError as e:
                raise BusinessError(f"{l['rm_name']} is issued in whole pieces." if "whole" in str(e) else f"{l['rm_name']}: {e}.")
            if q <= 0:
                raise BusinessError(f"Issued quantity of {l['rm_name']} must be more than zero.")
            if q > l["qty_per_batch"] * 1.25:
                raise BusinessError(f"{l['rm_name']}: {q:g} is more than 25% above the BOM ({l['qty_per_batch']:g}). Check the quantity.")
            if q > bal.get(l["rm_id"], 0) + 1e-9:
                raise BusinessError(f"Not enough {l['rm_name']}: need {q:g} {l['uom']}, stock is {bal.get(l['rm_id'], 0):g}. Raise a purchase order first.")
            qty[l["rm_id"]] = q
        d, cost = today(), 0
        for l in [l for l in lines if l["rm_id"] in qty]:
            q, rate = qty[l["rm_id"]], rates.get(l["rm_id"], l["std_rate"])
            cost += q * rate
            _post_rm(con, d, l["rm_id"], "PRODUCTION ISSUE", batch_no, 0, q, rate)
            insert(con, "production_material_consumption", dict(batch_no=batch_no, production_date=d, product_id=b["product_id"], rm_id=l["rm_id"],
                                                                standard_qty=l["qty_per_batch"], actual_qty_issued=r3(q), variance_qty=r3(q - l["qty_per_batch"]),
                                                                variance_pct=round((q - l["qty_per_batch"]) / l["qty_per_batch"] * 100, 2),
                                                                rate=round(rate, 4), actual_cost=r2(q * rate)))
        con.execute("UPDATE production_batches SET material_cost=? WHERE batch_no=?", (r2(cost), batch_no))
        con.execute("UPDATE production_workflow SET status='Materials Issued', issued_by=?, issued_at=? WHERE batch_no=?", (user["user_id"], now_str(), batch_no))
        over = [l["rm_name"] for l in lines if l["rm_id"] in qty and qty[l["rm_id"]] > l["qty_per_batch"] + 1e-9]
        audit(con, user, "MATERIALS_ISSUED", "Stores", batch_no, r2(cost),
              f"{len(qty)} materials issued" + (f"; above BOM: {', '.join(over)}" if over else "") +
              (f"; {len(deferred)} packaging item(s) to be issued with the output" if deferred else ""), None, dict(issued=qty, packaging_at_output=deferred))


def complete_batch(con, user, batch_no, actual_output, wastage_reason, damaged_packaging=None, cartons_used=None):
    """Record good output. Packaging not issued earlier is consumed now from what was actually packed:
    per-packet items (pouches, labels) = good packets + damaged; cartons = cartons actually used (default: full cartons)."""
    actual = _num(actual_output, "Actual output", integer=True)
    damaged = _num(damaged_packaging or 0, "Damaged packaging", integer=True, allow_zero=True)
    cartons_in = None if str(cartons_used if cartons_used is not None else "").strip() == "" else _num(cartons_used, "Cartons used", integer=True, allow_zero=True)
    with tx(con):
        if batch_status(con, batch_no) != "Materials Issued":
            raise BusinessError("Only batches with materials issued can be completed.")
        b = con.execute("SELECT b.*, p.product_name, p.net_weight_g FROM production_batches b JOIN products p USING(product_id) WHERE batch_no=?",
                        (batch_no,)).fetchone()
        exp = b["expected_output_packets"]
        if actual > exp:
            raise BusinessError(f"Actual output cannot be more than the BOM output of {exp} packets.")
        reason = (wastage_reason or "").strip()
        if actual < exp and not reason:
            raise BusinessError("Give a wastage reason when output is below the expected quantity.")
        d, waste = today(), exp - actual
        # packaging consumed with the output
        h, lines = bom_for(con, b["product_id"])
        done = {r[0] for r in con.execute("SELECT rm_id FROM production_material_consumption WHERE batch_no=?", (batch_no,))}
        ppc = con.execute("SELECT packets_per_carton FROM products WHERE product_id=?", (b["product_id"],)).fetchone()[0]
        rates, extra_cost, cartons_rec = rm_avg_rates(con), 0.0, None
        for l in lines:
            if l["rm_id"] in done:
                continue
            if l["qty_per_packet"] >= 0.999:                      # one (or more) per packet: pouch, label
                q = int(round(l["qty_per_packet"] * actual)) + damaged
            else:                                                  # a carton holds 1/qty_per_packet packets
                q = cartons_in if cartons_in is not None else actual // ppc
                if q * ppc > actual + ppc - 1:
                    raise BusinessError(f"{q} cartons is more than {actual} packets need.")
                cartons_rec = q
            if q > rm_balance(con, l["rm_id"]) + 1e-9:
                raise BusinessError(f"Not enough {l['rm_name']}: need {q}, stock is {rm_balance(con, l['rm_id']):g}.")
            rate = rates.get(l["rm_id"], l["std_rate"])
            extra_cost += q * rate
            if q:
                _post_rm(con, d, l["rm_id"], "PRODUCTION ISSUE", batch_no, 0, q, rate)
            insert(con, "production_material_consumption", dict(batch_no=batch_no, production_date=d, product_id=b["product_id"], rm_id=l["rm_id"],
                                                                standard_qty=l["qty_per_batch"], actual_qty_issued=q, variance_qty=r3(q - l["qty_per_batch"]),
                                                                variance_pct=round((q - l["qty_per_batch"]) / l["qty_per_batch"] * 100, 2),
                                                                rate=round(rate, 4), actual_cost=r2(q * rate)))
        if extra_cost:
            con.execute("UPDATE production_batches SET material_cost=? WHERE batch_no=?", (r2((b["material_cost"] or 0) + extra_cost), batch_no))
        con.execute("INSERT OR REPLACE INTO production_run_extras (batch_no, damaged_packaging, cartons_used, loose_packets) VALUES (?,?,?,?)",
                    (batch_no, damaged, cartons_rec, actual - cartons_rec * ppc if cartons_rec is not None else None))
        b = con.execute("SELECT b.*, p.product_name, p.net_weight_g FROM production_batches b JOIN products p USING(product_id) WHERE batch_no=?",
                        (batch_no,)).fetchone()
        _post_fg(con, d, b["product_id"], "PRODUCTION", batch_no, actual, 0)
        con.execute("UPDATE production_batches SET production_date=?, actual_output_packets=?, wastage_packets=?, wastage_kg=?, yield_pct=?, "
                    "wastage_reason=?, material_cost_per_packet=?, qc_status='Passed' WHERE batch_no=?",
                    (d, actual, waste, r3(waste * b["net_weight_g"] / 1000), round(actual / exp * 100, 2), reason or "None",
                     r2(b["material_cost"] / actual), batch_no))
        con.execute("UPDATE production_workflow SET status='Completed', completed_by=?, completed_at=? WHERE batch_no=?", (user["user_id"], now_str(), batch_no))
        audit(con, user, "BATCH_COMPLETED", "Production", batch_no, b["material_cost"],
              f"{b['product_name']}: {actual}/{exp} packets, yield {actual / exp * 100:.1f}%, wastage {waste}" + (f" ({reason})" if waste else "") +
              (f"; {damaged} packaging damaged" if damaged else "") + (f"; {cartons_rec} cartons used" if cartons_rec is not None else ""))


def run_variance(con, batch_no):
    """Planned vs actual for one run, with flags beyond the tolerance (app_settings.variance_tolerance_pct, default 3%).
    Ingredients are flagged in both directions; packaging only when MORE is used than planned (using fewer
    cartons is not waste - the loose packets are shown instead). Yield is flagged in both directions."""
    tol = setting(con, "variance_tolerance_pct")
    b = con.execute("SELECT b.*, p.product_name FROM production_batches b JOIN products p USING(product_id) WHERE batch_no=?", (batch_no,)).fetchone()
    if not b:
        return None
    lines = []
    for c in con.execute("SELECT c.*, m.rm_name, m.uom, m.category FROM production_material_consumption c JOIN raw_materials m USING(rm_id) "
                         "WHERE batch_no=? ORDER BY c.id", (batch_no,)).fetchall():
        pct = round((c["actual_qty_issued"] - c["standard_qty"]) / c["standard_qty"] * 100, 2) if c["standard_qty"] else 0.0
        pack = c["category"] == PACKAGING
        flag = (pct > tol + 1e-9) if pack else (abs(pct) > tol + 1e-9)
        lines.append(dict(rm_id=c["rm_id"], rm_name=c["rm_name"], uom=c["uom"], packaging=pack, standard=c["standard_qty"], actual=c["actual_qty_issued"],
                          variance=r3(c["actual_qty_issued"] - c["standard_qty"]), pct=pct, flag=flag, rate=c["rate"], cost=c["actual_cost"]))
    y = None
    if b["actual_output_packets"] is not None:
        ypct = round((b["actual_output_packets"] - b["expected_output_packets"]) / b["expected_output_packets"] * 100, 2)
        y = dict(expected=b["expected_output_packets"], actual=b["actual_output_packets"], pct=ypct, flag=abs(ypct) > tol + 1e-9)
    ex = con.execute("SELECT * FROM production_run_extras WHERE batch_no=?", (batch_no,)).fetchone()
    return dict(batch=dict(b), lines=lines, yield_=y, tolerance=tol, extras=dict(ex) if ex else None,
                flags=[l["rm_name"] for l in lines if l["flag"]] + (["Yield"] if y and y["flag"] else []))


def add_run_overhead(con, user, batch_no, category, amount, note=""):
    if category not in OVERHEAD_CATEGORIES:
        raise BusinessError("Choose Labour, Power/Gas or Other.")
    amt = M.rupees(_num(amount, "Amount"))
    with tx(con):
        st = batch_status(con, batch_no)
        if st not in ("Materials Issued", "Completed"):
            raise BusinessError("Overheads can be added once materials are issued.")
        con.execute("INSERT INTO batch_overheads (batch_no, category, amount, note, recorded_by, recorded_at) VALUES (?,?,?,?,?,?)",
                    (batch_no, category, M.f(amt), (note or "").strip()[:80], user["user_id"], now_str()))
        audit(con, user, "RUN_OVERHEAD_ADDED", "Costing", batch_no, M.f(amt), f"{category} ₹ {amt:,.2f}" + (f" - {note.strip()[:80]}" if note else ""))


def run_cost(con, batch_no):
    """Cost of one run: materials & packaging at moving weighted-average cost when issued + overheads recorded for the run.
    Cost per packet = total / good packets (Decimal, rounded to paise once at the end)."""
    b = con.execute("SELECT b.*, p.selling_rate, p.product_name FROM production_batches b JOIN products p USING(product_id) WHERE batch_no=?", (batch_no,)).fetchone()
    if not b:
        return None
    cons = con.execute("SELECT c.rm_id, m.rm_name, m.category, c.actual_qty_issued, c.rate, c.actual_cost FROM production_material_consumption c "
                       "JOIN raw_materials m USING(rm_id) WHERE batch_no=? ORDER BY c.id", (batch_no,)).fetchall()
    ingredients = sum((M.D(c["actual_cost"]) for c in cons if c["category"] != PACKAGING), Decimal(0))
    packaging = sum((M.D(c["actual_cost"]) for c in cons if c["category"] == PACKAGING), Decimal(0))
    oh = {cat: M.D(v) for cat, v in con.execute("SELECT category, SUM(amount) FROM batch_overheads WHERE batch_no=? GROUP BY category", (batch_no,))}
    overheads = sum(oh.values(), Decimal(0))
    total = ingredients + packaging + overheads
    good = b["actual_output_packets"]
    per = M.rupees(total / good) if good else None
    return dict(batch_no=batch_no, product=b["product_name"], ingredients=M.f(ingredients), packaging=M.f(packaging),
                overheads={k: M.f(v) for k, v in oh.items()}, overhead_total=M.f(overheads), total=M.f(total), good=good,
                per_packet=float(per) if per is not None else None, selling_rate=b["selling_rate"],
                margin=float(M.rupees(M.D(b["selling_rate"]) - per)) if per is not None else None,
                margin_pct=float(M.rupees((M.D(b["selling_rate"]) - per) * 100 / M.D(b["selling_rate"]))) if per is not None else None,
                lines=[dict(c) for c in cons], method="Moving weighted-average cost at the time of issue")


def cancel_batch(con, user, batch_no):
    with tx(con):
        if batch_status(con, batch_no) != "Planned":
            raise BusinessError("Only planned batches (before materials are issued) can be cancelled.")
        con.execute("UPDATE production_workflow SET status='Cancelled', cancelled_by=?, cancelled_at=? WHERE batch_no=?", (user["user_id"], now_str(), batch_no))
        con.execute("UPDATE production_batches SET qc_status='Cancelled' WHERE batch_no=?", (batch_no,))
        audit(con, user, "BATCH_CANCELLED", "Production", batch_no, None, "Planned batch cancelled")


# =========================================================================== 7-8. GST invoice & dispatch
def invoice_and_dispatch(con, user, order_no, vehicle_no, driver_name):
    vehicle = (vehicle_no or "").strip().upper()
    if len(vehicle) < 4:
        raise BusinessError("Enter the vehicle number.")
    with tx(con):
        o = con.execute("SELECT * FROM sales_orders WHERE order_no=?", (order_no,)).fetchone()
        if not o or o["status"] != "Pending Dispatch":
            raise BusinessError("Only verified orders waiting for dispatch can be invoiced.")
        c = con.execute("SELECT * FROM customers WHERE customer_id=?", (o["customer_id"],)).fetchone()
        lines, fg = order_lines(con, order_no), fg_balances(con)
        short = [f"{l['product_name']} (need {l['qty_packets']}, have {fg.get(l['product_id'], 0)})" for l in lines if fg.get(l["product_id"], 0) < l["qty_packets"]]
        if short:
            raise BusinessError("Not enough finished stock: " + "; ".join(short) + ". Complete production first.")
        d = today(); ino, dno = next_no(con, "INV", d), next_no(con, "DC")
        inter = c["state"] != COMPANY_STATE
        disc = setting(con, "distributor_discount_pct") if c["customer_type"] == "Distributor" else 0.0
        sub = cg_t = ig_t = Decimal(0); cartons = 0; rows = []
        for l in lines:
            taxable = M.line_taxable(l["qty_packets"], l["rate"], disc); g = l["gst_rate"]
            cg, sg, ig = M.gst_split(taxable, g, inter)
            rows.append(dict(invoice_no=ino, product_id=l["product_id"], hsn_code=l["hsn_code"], qty_packets=l["qty_packets"], rate=l["rate"],
                             discount_pct=disc, taxable_value=M.f(taxable), gst_rate=g, cgst=M.f(cg), sgst=M.f(sg), igst=M.f(ig),
                             line_total=M.f(taxable + cg + sg + ig)))
            sub += taxable; cg_t += cg; ig_t += ig; cartons += math.ceil(l["qty_packets"] / l["packets_per_carton"])
        gross = sub + 2 * cg_t + ig_t
        total, roff = M.round_off(gross)
        total = int(total)
        insert(con, "invoices", dict(invoice_no=ino, invoice_date=d, order_no=order_no, customer_id=c["customer_id"], place_of_supply=c["state"],
                                     supply_type="Inter-state (IGST)" if inter else "Intra-state (CGST+SGST)", taxable_value=M.f(sub), cgst=M.f(cg_t),
                                     sgst=M.f(cg_t), igst=M.f(ig_t), round_off=M.f(roff), invoice_total=total,
                                     due_date=(date.fromisoformat(d) + timedelta(days=c["credit_days"] or 0)).isoformat(), generated_by=user["user_id"],
                                     amount_paid=0, balance_due=total, payment_status="Unpaid"))
        for r in rows:
            insert(con, "invoice_items", r)
            _post_fg(con, d, r["product_id"], "DISPATCH", ino, 0, r["qty_packets"])
        insert(con, "dispatches", dict(dispatch_no=dno, dispatch_date=d, invoice_no=ino, order_no=order_no, vehicle_no=vehicle[:20],
                                       driver_name=(driver_name or "").strip()[:40], no_of_cartons=cartons,
                                       eway_bill_no="REQUIRED - generate on GST portal" if (total > 50000 or inter) else "", delivery_status="In Transit"))
        con.execute("UPDATE sales_orders SET status='Dispatched', invoice_no=? WHERE order_no=?", (ino, order_no))
        audit(con, user, "INVOICED_AND_DISPATCHED", "Billing", ino, total,
              f"{order_no} → {c['customer_name']}: taxable ₹ {sub:,.2f}, GST ₹ {2 * cg_t + ig_t:,.2f}, {cartons} carton(s) on {vehicle[:20]}",
              dict(order_status="Pending Dispatch"), dict(order_status="Dispatched", dispatch_no=dno))
    return ino


def mark_delivered(con, user, invoice_no):
    with tx(con):
        d = con.execute("SELECT dispatch_no, delivery_status FROM dispatches WHERE invoice_no=?", (invoice_no,)).fetchone()
        if not d or d["delivery_status"] == "Delivered":
            raise BusinessError("This dispatch is already delivered.")
        con.execute("UPDATE dispatches SET delivery_status='Delivered' WHERE dispatch_no=?", (d["dispatch_no"],))
        audit(con, user, "DELIVERED", "Billing", invoice_no, None, f"Delivery {d['dispatch_no']} confirmed",
              dict(delivery_status=d["delivery_status"]), dict(delivery_status="Delivered"))


def tax_preview(con, order_no):
    """What the GST invoice would be if raised now: place of supply decides CGST+SGST (Tamil Nadu) or IGST."""
    o = con.execute("SELECT c.state, c.customer_type FROM sales_orders o JOIN customers c USING(customer_id) WHERE order_no=?", (order_no,)).fetchone()
    if not o:
        return None
    inter = o["state"] != COMPANY_STATE
    disc = setting(con, "distributor_discount_pct") if o["customer_type"] == "Distributor" else 0.0
    sub = cg = ig = Decimal(0)
    for l in order_lines(con, order_no):
        t = M.line_taxable(l["qty_packets"], l["rate"], disc); a, b, c = M.gst_split(t, l["gst_rate"], inter)
        sub += t; cg += a; ig += c
    total, roff = M.round_off(sub + 2 * cg + ig)
    return dict(place_of_supply=o["state"], inter=inter, discount_pct=disc, taxable=M.f(sub), cgst=M.f(cg), sgst=M.f(cg), igst=M.f(ig),
                total=int(total), kind="IGST (inter-state)" if inter else "CGST + SGST (intra-state)")


def cancel_invoice(con, user, invoice_no, reason, goods_returned):
    """A posted invoice is never deleted: it is cancelled by a credit note for the full value (GST reversed).
    If the goods came back, finished-goods stock is received back against the credit note number."""
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise BusinessError("Give the reason for the credit note.")
    with tx(con):
        inv = con.execute("SELECT * FROM invoices WHERE invoice_no=?", (invoice_no,)).fetchone()
        if not inv:
            raise BusinessError("Invoice not found.")
        if con.execute("SELECT 1 FROM credit_notes WHERE invoice_no=?", (invoice_no,)).fetchone():
            raise BusinessError("This invoice already has a credit note.")
        if inv["amount_paid"]:
            raise BusinessError("Payments are recorded against this invoice - settle or refund them before issuing a credit note.")
        d = today(); cn = next_no(con, "CN", d)
        if goods_returned:
            for it in con.execute("SELECT product_id, qty_packets FROM invoice_items WHERE invoice_no=?", (invoice_no,)).fetchall():
                _post_fg(con, d, it["product_id"], "CREDIT NOTE RETURN", cn, it["qty_packets"], 0)
            con.execute("UPDATE dispatches SET delivery_status='Returned' WHERE invoice_no=?", (invoice_no,))
        con.execute("INSERT INTO credit_notes (cn_no, cn_date, invoice_no, customer_id, reason, taxable_value, cgst, sgst, igst, total, goods_returned, "
                    "created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (cn, d, invoice_no, inv["customer_id"], reason[:200], inv["taxable_value"], inv["cgst"], inv["sgst"], inv["igst"], inv["invoice_total"],
                     1 if goods_returned else 0, user["user_id"], now_str()))
        con.execute("UPDATE invoices SET balance_due=0, payment_status='Cancelled (credit note)' WHERE invoice_no=?", (invoice_no,))
        con.execute("UPDATE sales_orders SET status='Cancelled', remarks=? WHERE order_no=?", (f"Invoice cancelled by credit note {cn}", inv["order_no"]))
        audit(con, user, "CREDIT_NOTE_ISSUED", "Billing", invoice_no, -inv["invoice_total"], f"{cn}: {reason[:200]}" + (" - goods returned to stock" if goods_returned else ""),
              dict(balance_due=inv["balance_due"], payment_status=inv["payment_status"]), dict(credit_note=cn, balance_due=0))
    return cn


# =========================================================================== 9. payments
def record_receipt(con, user, invoice_no, amount, mode, reference):
    amt = round(_num(amount, "Amount"))
    if mode not in PAY_MODES:
        raise BusinessError("Choose a payment mode.")
    ref = (reference or "").strip()
    if mode != "Cash" and len(ref) < 4:
        raise BusinessError("Enter the UTR / cheque reference for non-cash payments.")
    with tx(con):
        inv = con.execute("SELECT i.*, c.customer_name, c.salesman_id FROM invoices i JOIN customers c USING(customer_id) WHERE invoice_no=?",
                          (invoice_no,)).fetchone()
        if not inv:
            raise BusinessError("Invoice not found.")
        if amt > inv["balance_due"]:
            raise BusinessError(f"Amount is more than the balance due (₹ {inv['balance_due']:,}).")
        rno = next_no(con, "RCPT"); paid = inv["amount_paid"] + amt; bal = inv["invoice_total"] - paid
        status = "Paid" if bal <= 0 else "Partially Paid"
        insert(con, "customer_payments", dict(receipt_no=rno, receipt_date=today(), customer_id=inv["customer_id"], invoice_no=invoice_no, amount=amt,
                                              mode=mode, reference=ref[:40], collected_by=inv["salesman_id"], recorded_by=user["user_id"]))
        con.execute("UPDATE invoices SET amount_paid=?, balance_due=?, payment_status=? WHERE invoice_no=?", (paid, bal, status, invoice_no))
        audit(con, user, "PAYMENT_RECEIVED", "Accounts", rno, amt, f"{inv['customer_name']} against {invoice_no} by {mode}",
              dict(balance_due=inv["balance_due"], payment_status=inv["payment_status"]), dict(balance_due=bal, payment_status=status))
    return rno


def pay_supplier(con, user, po_no, mode, reference):
    if mode not in PAY_MODES:
        raise BusinessError("Choose a payment mode.")
    with tx(con):
        po = con.execute("SELECT p.*, s.supplier_name FROM purchase_orders p JOIN suppliers s USING(supplier_id) WHERE po_no=?", (po_no,)).fetchone()
        if not po or po["status"] != "Received":
            raise BusinessError("Only received purchase orders can be paid.")
        if po["payment_status"] == "Paid":
            raise BusinessError("This purchase order is already paid.")
        sp = next_no(con, "SP")
        insert(con, "supplier_payments", dict(payment_no=sp, payment_date=today(), supplier_id=po["supplier_id"], po_no=po_no,
                                              amount=po["total_amount"], mode=mode, recorded_by=user["user_id"]))
        con.execute("UPDATE purchase_orders SET payment_status='Paid' WHERE po_no=?", (po_no,))
        audit(con, user, "SUPPLIER_PAID", "Accounts", sp, po["total_amount"], f"{po['supplier_name']} for {po_no} by {mode} {(reference or '').strip()[:40]}",
              dict(payment_status="Unpaid"), dict(payment_status="Paid"))
    return sp


# =========================================================================== Phase 5: expenses (overheads for costing)
def add_expense(con, user, form):
    from .costing import EXPENSE_CATEGORIES
    category = form.get("category")
    if category not in EXPENSE_CATEGORIES:
        raise BusinessError("Choose an expense category.")
    amount = _num(form.get("amount"), "Amount")
    gst = _num(form.get("gst_rate") or 0, "GST rate", allow_zero=True)
    if gst not in (0, 5, 12, 18, 28):
        raise BusinessError("GST rate must be 0, 5, 12, 18 or 28%.")
    try:
        d = date.fromisoformat(form.get("expense_date") or "")
    except ValueError:
        raise BusinessError("Enter the expense date.")
    if d > date.today():
        raise BusinessError("Expense date cannot be in the future.")
    mode = form.get("payment_mode") or "Bank"
    if mode not in ("Bank", "Cash", "UPI", "Cheque"):
        raise BusinessError("Choose how it was paid.")
    paid_to = (form.get("paid_to") or "").strip()
    if not paid_to:
        raise BusinessError("Enter who was paid.")
    with tx(con):
        n = max([int(r[0].split("-")[-1]) for r in con.execute("SELECT expense_id FROM expenses") if r[0].split("-")[-1].isdigit()] or [0]) + 1
        eid = f"EXP-{n:03d}"
        row = dict(expense_id=eid, expense_date=d.isoformat(), month=d.isoformat()[:7], category=category, cost_type=EXPENSE_CATEGORIES[category],
                   paid_to=paid_to[:60], amount=r2(amount), gst_rate=gst, gst_amount=r2(amount * gst / 100), payment_mode=mode)
        insert(con, "expenses", row)
        audit(con, user, "EXPENSE_RECORDED", "Costing", eid, r2(amount), f"{category} ({row['cost_type']}) for {row['month']} - {paid_to[:60]}", None, row)
    return eid


# =========================================================================== Phase 6. stock count & adjustment
COUNT_REASONS = ["Spillage / handling loss", "Damaged / rat-bitten packets", "Moisture / weight loss", "Expired / spoiled",
                 "Counting error in earlier count", "Found - not recorded earlier"]


def fg_cost_rates(con):
    """Average material cost per packet from completed batches - the value of one finished packet at cost."""
    return {r[0]: r[1] for r in con.execute("SELECT product_id, SUM(material_cost)/SUM(actual_output_packets) FROM production_batches "
                                            "WHERE actual_output_packets > 0 GROUP BY product_id")}


def record_stock_count(con, user, form):
    """Store keeper enters physical counts. System qty = ledger balance at the moment of saving. Nothing is posted to stock here."""
    d = form.get("count_date") or today()
    try:
        d = date.fromisoformat(d).isoformat()
    except ValueError:
        raise BusinessError("Count date is not a valid date.")
    if d > today():
        raise BusinessError("Count date cannot be in the future.")
    item_type = form.get("item_type")
    if item_type not in ("Raw Material", "Finished Good"):
        raise BusinessError("Choose raw materials or finished goods.")
    ids = [r[0] for r in con.execute("SELECT rm_id FROM raw_materials ORDER BY rm_id" if item_type == "Raw Material"
                                     else "SELECT product_id FROM products ORDER BY product_id")]
    entered = {i: form.get(f"qty_{i}") for i in ids if (form.get(f"qty_{i}") or "").strip() != ""}
    if not entered:
        raise BusinessError("Enter the physical count for at least one item.")
    saved = []
    with tx(con):
        for item_id, raw in entered.items():
            qty = _num(raw, f"Physical count of {item_id}", integer=(item_type == "Finished Good"), allow_zero=True)
            system = rm_balance(con, item_id) if item_type == "Raw Material" else fg_balance(con, item_id)
            diff = r3(qty - system)
            reason = (form.get(f"reason_{item_id}") or "").strip()
            if diff != 0 and reason not in COUNT_REASONS:
                raise BusinessError(f"{item_id}: choose a reason for the difference of {diff:g}.")
            insert(con, "monthly_stock_audit", dict(count_date=d, item_type=item_type, item_id=item_id, system_qty=r3(system),
                                                    physical_qty=r3(qty), difference=diff, counted_by=user["username"], verified_by=None,
                                                    remarks=reason if diff else "Matched"))
            saved.append((item_id, diff))
        diffs = [s for s in saved if s[1]]
        audit(con, user, "STOCK_COUNTED", "Audit", d, None,
              f"{item_type}: {len(saved)} item(s) counted, {len(diffs)} difference(s) " + ", ".join(f"{i} {q:+g}" for i, q in diffs))
    return len(saved), len([s for s in saved if s[1]])


def unposted_counts(con):
    return con.execute("SELECT a.*, COALESCE(m.rm_name, p.product_name) AS name, COALESCE(m.uom,'packets') AS uom FROM monthly_stock_audit a "
                       "LEFT JOIN raw_materials m ON m.rm_id=a.item_id LEFT JOIN products p ON p.product_id=a.item_id "
                       "LEFT JOIN stock_adjustments s ON s.count_id=a.id WHERE a.difference <> 0 AND s.id IS NULL "
                       "ORDER BY a.count_date DESC, a.item_type DESC, a.item_id").fetchall()


def post_adjustment(con, user, count_id):
    """Approve one count difference and post it to the stock ledger (dated today, so the ledger stays in date order).
    Segregation of duties: the person who counted cannot approve. Each count line can be posted once only."""
    with tx(con):
        a = con.execute("SELECT * FROM monthly_stock_audit WHERE id=?", (count_id,)).fetchone()
        if not a:
            raise BusinessError("Stock count line not found.")
        if not a["difference"]:
            raise BusinessError("This count matched the system - there is nothing to post.")
        if con.execute("SELECT 1 FROM stock_adjustments WHERE count_id=?", (count_id,)).fetchone():
            raise BusinessError("This difference has already been posted.")
        if (a["counted_by"] or "").strip().lower() in {user["username"].lower(), (user.get("full_name") or "").strip().lower()}:
            raise BusinessError("You counted this stock, so someone else must approve the adjustment.")
        n = max([int(r[0].split("-")[-1]) for r in con.execute("SELECT adjustment_ref FROM stock_adjustments")] or [0]) + 1
        ref = f"ADJ-{n:04d}"
        d, qty = today(), a["difference"]
        if a["item_type"] == "Raw Material":
            rate = r2(rm_avg_rates(con).get(a["item_id"], 0))
            bal = _post_rm(con, d, a["item_id"], "STOCK ADJUSTMENT", ref, max(qty, 0), max(-qty, 0), rate)
        else:
            if qty != int(qty):
                raise BusinessError("Finished-goods differences must be whole packets.")
            rate = r2(fg_cost_rates(con).get(a["item_id"], 0))
            bal = _post_fg(con, d, a["item_id"], "STOCK ADJUSTMENT", ref, max(int(qty), 0), max(-int(qty), 0))
        value = r2(qty * rate)
        row = dict(adjustment_ref=ref, count_id=count_id, item_type=a["item_type"], item_id=a["item_id"], qty=r3(qty), rate=rate, value=value,
                   txn_date=d, reason=a["remarks"], counted_by=a["counted_by"], approved_by=user["username"], posted_at=now_str())
        insert(con, "stock_adjustments", row)
        audit(con, user, "STOCK_ADJUSTMENT_POSTED", "Audit", ref, value,
              f"{a['item_type']} {a['item_id']} {qty:+g} from count of {a['count_date']} ({a['remarks']}); new balance {bal:g}", None, row)
    return ref
