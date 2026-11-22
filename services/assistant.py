"""BIZORA AI Business Assistant - answers questions from the BIZORA database, never from general knowledge.

Pipeline (each step is a function below):
    question -> nlp.understand()        intent + confidence + period / top-N / product / material / customer
             -> safety rules            write requests, raw SQL and security questions are refused (no data read)
             -> permission check        the same role matrix as the screens; salesmen are limited to their territory
             -> business query engine   fixed, parameterised SELECT templates only - each validated before it runs,
                                        on a READ-ONLY connection that cannot see the security tables
             -> data processing         totals, shares, comparisons, ageing
             -> response generation     plain-language answer + table + recommendations + links + follow-ups
             -> audit log               every question, its intent, outcome and row count (assistant_messages)
"""
import json
import math
import re
import time
from datetime import date, datetime, timedelta

from flask import url_for

from . import costing as C, forecast as F, nlp, permissions as P, transactions as T
from .formatting import inr, nice_date

# ============================================================================== storage (new tables only)
SCHEMA = """
CREATE TABLE IF NOT EXISTS assistant_conversations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT NOT NULL,
    title       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_asst_conv_user ON assistant_conversations (user_id, updated_at);
-- every question asked: the chat history AND the assistant's audit log
CREATE TABLE IF NOT EXISTS assistant_messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES assistant_conversations(id),
    created_at      TEXT NOT NULL,
    user_id         TEXT NOT NULL, username TEXT NOT NULL, role TEXT NOT NULL,
    question        TEXT NOT NULL,
    intent          TEXT NOT NULL,
    confidence      REAL,
    outcome         TEXT NOT NULL CHECK (outcome IN ('answered','denied','blocked','unknown','error')),
    rows_returned   INTEGER NOT NULL DEFAULT 0,
    elapsed_ms      INTEGER,
    response_json   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_asst_msg_conv ON assistant_messages (conversation_id, id);
CREATE INDEX IF NOT EXISTS ix_asst_msg_time ON assistant_messages (created_at);
"""


def init(con):
    con.executescript(SCHEMA)


# ============================================================================== SQL guard
FORBIDDEN_SQL = re.compile(r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum|reindex|truncate|grant)\b", re.I)
FORBIDDEN_TABLES = re.compile(r"\b(user_credentials|auth_audit_log|users|assistant_messages|assistant_conversations|sqlite_master|sqlite_schema)\b", re.I)


class QueryRejected(Exception):
    pass


def validate_sql(sql):
    """Defence in depth: the assistant only runs its own templates, and each is checked here before it runs."""
    s = sql.strip()
    if not re.match(r"^(select|with)\b", s, re.I):
        raise QueryRejected("only SELECT statements are allowed")
    if ";" in s.rstrip(";"):
        raise QueryRejected("one statement only")
    if FORBIDDEN_SQL.search(s):
        raise QueryRejected("statement contains a write or schema keyword")
    if FORBIDDEN_TABLES.search(s):
        raise QueryRejected("statement touches a protected table")
    return s


class Ctx:
    """What one question may see: read-only connection, user, scope, and a row counter for the audit log."""

    def __init__(self, con, user, today=None):
        self.con, self.user, self.role = con, user, user["role"]
        self.today = today or date.today()
        self.scope = user.get("salesman_id") if user["role"] in P.SCOPED_ROLES else None
        self.city = None
        self.products = []
        self.rows = 0
        self.tables = set()

    def q(self, sql, *args):
        rows = self.con.execute(validate_sql(sql), args).fetchall()
        self.rows += len(rows)
        self.tables |= set(re.findall(r"\b(?:from|join)\s+([a-z_]+)", sql, re.I))
        return rows

    def one(self, sql, *args):
        r = self.q(sql, *args)
        return r[0] if r else None

    def can(self, *perms):
        return any(P.has(self.role, p) for p in perms)

    def cust_filter(self, alias="c"):
        """SQL fragment + args: a salesman's territory, and a city when the user named one ('only Coimbatore customers')."""
        frag, args = "", []
        if self.scope:
            frag += f" AND {alias}.salesman_id = ?"; args.append(self.scope)
        if self.city:
            frag += f" AND {alias}.city = ?"; args.append(self.city)
        return frag, args

    def prod_filter(self, alias="ii"):
        if not self.products:
            return "", []
        return f" AND {alias}.product_id IN ({','.join('?' * len(self.products))})", list(self.products)

    def where(self):
        """Words for the answer: '(your territory, Coimbatore, Murukku 200 g)'."""
        bits = (["your territory"] if self.scope else []) + ([self.city] if self.city else []) + self.product_names()
        return f" ({', '.join(bits)})" if bits else ""

    def product_names(self):
        if not self.products:
            return []
        return [r[0] for r in self.q(f"SELECT product_name FROM products WHERE product_id IN ({','.join('?' * len(self.products))}) ORDER BY product_id",
                                     *self.products)]


def link(endpoint, **kw):
    try:
        return url_for(endpoint, **kw)
    except Exception:          # outside a request (unit use) - links are optional
        return None


def rs(x, dec=0):
    return "₹ " + inr(x, dec)


# ============================================================================== intents: permissions, examples, follow-ups
INTENTS = {
    "sales_summary":   dict(perms=(P.DASH_SALES, "billing.view"), title="Sales", example="What are today's sales?"),
    "pending_orders":  dict(perms=("orders.view",), title="Pending orders", example="How many orders are pending?"),
    "low_stock":       dict(perms=("inventory.view", P.DASH_INVENTORY), title="Low stock", example="Which products are low in stock?"),
    "top_customers":   dict(perms=(P.DASH_SALES, "billing.view"), title="Top customers", example="Who are my top 5 customers?"),
    "outstanding":     dict(perms=("payments.view", P.DASH_RECEIVABLES), title="Outstanding payments", example="What is my pending payment?"),
    "customer_balance": dict(perms=("payments.view", P.DASH_RECEIVABLES), title="Customer balance", example="How much does Bharath Super Market owe?"),
    "product_profit":  dict(perms=("costing.view",), title="Product profit", example="Which product gives maximum profit?"),
    "purchase_recommendation": dict(perms=("purchases.view",), title="Purchase recommendation", example="Which raw materials should I purchase?"),
    "top_products":    dict(perms=(P.DASH_SALES, "billing.view"), title="Top products", example="Which products sell the most this month?"),
    "production_summary": dict(perms=("production.view", P.DASH_PRODUCTION), title="Production", example="How much did we produce in October?"),
    "gst_summary":     dict(perms=("billing.view",), title="GST", example="How much GST did we collect last month?"),
    "item_stock":      dict(perms=("inventory.view",), title="Item stock", example="How much potato do we have?"),
    "supplier_payables": dict(perms=("purchases.view", "payments.view"), title="Supplier payables", example="How much do we owe suppliers?"),
    "business_overview": dict(perms=(), title="Overview", example="How is the business doing?"),
    "sales_forecast":  dict(perms=("forecast.view",), title="Sales forecast", example="What will we sell in the next 4 weeks?"),
    "inventory_forecast": dict(perms=("forecast.view",), title="Inventory prediction", example="Which materials will run out soon?"),
}
FOLLOW_UPS = {
    "sales_summary": ["Who are my top 5 customers?", "Which products sell the most?", "How many orders are pending?"],
    "pending_orders": ["Which products are low in stock?", "What are today's sales?"],
    "low_stock": ["Which raw materials should I purchase?", "How many orders are pending?"],
    "top_customers": ["What is my pending payment?", "Which products sell the most?"],
    "outstanding": ["Who are my top 5 customers?", "What are today's sales?"],
    "customer_balance": ["What is my pending payment?"],
    "product_profit": ["How much did we produce last month?", "Which products sell the most?"],
    "purchase_recommendation": ["Which products are low in stock?", "How much do we owe suppliers?"],
    "top_products": ["Which product gives maximum profit?", "Who are my top 5 customers?"],
    "production_summary": ["Which product gives maximum profit?", "Which raw materials should I purchase?"],
    "gst_summary": ["What are the sales this month?", "How much do we owe suppliers?"],
    "item_stock": ["Which products are low in stock?", "Which raw materials should I purchase?"],
    "supplier_payables": ["Which raw materials should I purchase?", "What is my pending payment?"],
    "business_overview": ["What is my pending payment?", "Which products are low in stock?", "Which product gives maximum profit?"],
    "sales_forecast": ["Which materials will run out soon?", "And for Murukku 200 g?", "Which product gives maximum profit?"],
    "inventory_forecast": ["Which raw materials should I purchase?", "When will potato run out?", "What will we sell in the next 4 weeks?"],
}


def permitted(role, intent):
    spec = INTENTS.get(intent)
    return bool(spec) and (not spec["perms"] or any(P.has(role, p) for p in spec["perms"]))


def examples_for(role):
    return [s["example"] for k, s in INTENTS.items() if k != "business_overview" and permitted(role, k)]


def suggestions(role, intent):
    pool = FOLLOW_UPS.get(intent, []) + examples_for(role)
    out = []
    for q in pool:
        k = nlp.understand(q, date.today())["intent"]
        if permitted(role, k) and q not in out:
            out.append(q)
    return out[:3]


# ============================================================================== period helpers
def latest_date(ctx, kind):
    if kind == "invoices":
        f, a = ctx.cust_filter()
        r = ctx.one("SELECT MAX(i.invoice_date) FROM invoices i JOIN customers c USING(customer_id) WHERE 1=1" + f, *a)
    elif kind == "production":
        r = ctx.one("SELECT MAX(production_date) FROM production_batches WHERE actual_output_packets IS NOT NULL")
    else:
        r = ctx.one("SELECT MAX(po_date) FROM purchase_orders")
    return date.fromisoformat(r[0]) if r and r[0] else None


def resolve_period(ctx, u, kind, count_sql, args=()):
    """Use the user's period; if none was named, use this month - and if that is empty, the latest month with data.
    Returns (start, end, label, note)."""
    if u["explicit_period"]:
        return u["start"], u["end"], u["period"], None
    s = ctx.today.replace(day=1)
    start, end, label = s, ctx.today, ctx.today.strftime("%B %Y")
    n = ctx.one(count_sql, start.isoformat(), end.isoformat(), *args)[0]
    if n:
        return start, end, label, None
    last = latest_date(ctx, kind)
    if not last:
        return start, end, label, None
    ls, le = nlp.month_bounds(last.year, last.month)
    return ls, le, ls.strftime("%B %Y"), f"Nothing recorded in {label} yet, so this is the latest month with data: **{ls.strftime('%B %Y')}**."


def period_text(start, end):
    return nice_date(start.isoformat()) if start == end else f"{nice_date(start.isoformat())} to {nice_date(end.isoformat())}"


def pct(a, b):
    return round((a - b) * 100 / b, 1) if b else None


# ============================================================================== answer handlers
def h_sales_summary(ctx, u):
    f, a = ctx.cust_filter()
    pf, pa = ctx.prod_filter()
    base = ("FROM invoice_items ii JOIN invoices i USING(invoice_no) JOIN customers c USING(customer_id) WHERE i.invoice_date BETWEEN ? AND ?" + f + pf)
    cnt = "SELECT COUNT(*) " + base
    start, end, label, note = resolve_period(ctx, u, "invoices", cnt, a + pa)
    s, e = start.isoformat(), end.isoformat()
    if ctx.products:
        inv = ctx.one("SELECT COUNT(DISTINCT i.invoice_no), COALESCE(SUM(ii.taxable_value),0), COALESCE(SUM(ii.cgst+ii.sgst+ii.igst),0), "
                      "COALESCE(SUM(ii.line_total),0), COALESCE(SUM(ii.qty_packets),0) " + base, s, e, *a, *pa)
    else:
        inv = ctx.one("SELECT COUNT(*), COALESCE(SUM(i.taxable_value),0), COALESCE(SUM(i.cgst+i.sgst+i.igst),0), COALESCE(SUM(i.invoice_total),0), 0 "
                      "FROM invoices i JOIN customers c USING(customer_id) WHERE i.invoice_date BETWEEN ? AND ?" + f, s, e, *a)
    fo, ao = ((" AND o.salesman_id = ?", [ctx.scope]) if ctx.scope else ("", []))
    if ctx.city:
        fo += " AND o.customer_id IN (SELECT customer_id FROM customers WHERE city = ?)"; ao = ao + [ctx.city]
    pfo, pao = ctx.prod_filter("i")
    orders = ctx.one("SELECT COUNT(DISTINCT o.order_no), COALESCE(SUM(i.line_amount),0) FROM sales_orders o JOIN sales_order_items i USING(order_no) "
                     "WHERE o.order_date BETWEEN ? AND ? AND o.status <> 'Cancelled'" + fo + pfo, s, e, *ao, *pao)
    text = [note] if note else []
    who = ctx.where()
    if inv[0] == 0:
        text.append(f"No invoices{who} for **{label}** ({period_text(start, end)}).")
        last = ctx.one("SELECT MAX(i.invoice_date) " + base.split(" WHERE ")[0] + " WHERE 1=1" + f + pf, *a, *pa)[0]
        if last:
            l = ctx.one("SELECT COUNT(DISTINCT i.invoice_no), COALESCE(SUM(ii.taxable_value),0) " + base.replace("BETWEEN ? AND ?", "= ?"), last, *a, *pa)
            text.append(f"The latest invoices are from **{nice_date(last)}**: {l[0]} invoices, {rs(l[1])} before GST.")
    else:
        qty = f", {inv[4]:,} packets" if ctx.products else ""
        text.append(f"Sales{who} for **{label}**: **{rs(inv[1])}** before GST from **{inv[0]}** invoice{'s' if inv[0] != 1 else ''}{qty} "
                    f"(GST {rs(inv[2], 2)}, invoice total {rs(inv[3])}).")
        days = (end - start).days + 1
        ps, pe = start - timedelta(days=days), start - timedelta(days=1)
        if label.endswith(str(start.year)) and start.day == 1 and days > 27:          # a calendar month: compare with the previous month
            ps = (start - timedelta(days=1)).replace(day=1); pe = start - timedelta(days=1)
        prev = ctx.one("SELECT COALESCE(SUM(ii.taxable_value),0) " + base, ps.isoformat(), pe.isoformat(), *a, *pa)[0]
        ch = pct(inv[1], prev)
        if ch is not None:
            text.append(f"That is **{'up' if ch >= 0 else 'down'} {abs(ch)}%** on the previous period ({period_text(ps, pe)}: {rs(prev)}).")
    if orders[0]:
        text.append(f"Orders received in the same period: {orders[0]} worth {rs(orders[1])} (before GST).")
    rows = ctx.q("SELECT p.product_name, SUM(ii.qty_packets), ROUND(SUM(ii.taxable_value),2) FROM invoice_items ii JOIN invoices i USING(invoice_no) "
                 "JOIN customers c USING(customer_id) JOIN products p ON p.product_id=ii.product_id WHERE i.invoice_date BETWEEN ? AND ?" + f + pf +
                 " GROUP BY ii.product_id ORDER BY 3 DESC", s, e, *a, *pa)
    table = (["Product", "Packets", "Sales ₹"], [list(r) for r in rows]) if rows else None
    chart = None
    if inv[0] and end > start:
        weekly = (end - start).days > 45
        grp = "date(i.invoice_date, 'weekday 0', '-6 days')" if weekly else "i.invoice_date"
        pts = ctx.q(f"SELECT {grp}, ROUND(SUM(ii.taxable_value),0) " + base + " GROUP BY 1 ORDER BY 1", s, e, *a, *pa)
        chart = dict(type="bar", title=("Weekly" if weekly else "Daily") + " sales before GST", unit="₹",
                     labels=[nice_date(r[0])[:6] for r in pts], series=[dict(name="Sales", values=[r[1] for r in pts])])
    elif rows:
        chart = dict(type="hbar", title="Sales by product", unit="₹", labels=[r[0] for r in rows], series=[dict(name="Sales", values=[r[2] for r in rows])])
    return dict(text=text, table=table, chart=chart, links=[("Sales register", link("reports.view", key="sales_register", start=s, end=e))],
                period=(start, end))


def h_pending_orders(ctx, u):
    fo, ao = (" AND o.salesman_id = ?", [ctx.scope]) if ctx.scope else ("", [])
    rows = ctx.q("SELECT o.order_no, o.order_date, c.customer_name, o.status, ROUND(SUM(i.line_amount),2) AS value "
                 "FROM sales_orders o JOIN customers c USING(customer_id) JOIN sales_order_items i USING(order_no) "
                 "WHERE o.status IN ('Pending Verification','Pending Dispatch')" + fo + " GROUP BY o.order_no ORDER BY o.order_date, o.order_no", *ao)
    if not rows:
        return dict(text=["There are **no pending orders**" + (" in your territory." if ctx.scope else ".")])
    fg = T.fg_balances(ctx.con)
    ver = [r for r in rows if r["status"] == "Pending Verification"]
    disp = [r for r in rows if r["status"] == "Pending Dispatch"]
    ready = [r for r in disp if all(fg.get(l["product_id"], 0) >= l["qty_packets"] for l in T.order_lines(ctx.con, r["order_no"]))]
    text = [f"**{len(rows)} orders are pending**, worth **{rs(sum(r['value'] for r in rows))}** before GST" + (" (your territory)." if ctx.scope else "."),
            f"- Waiting for verification: **{len(ver)}** ({rs(sum(r['value'] for r in ver))})",
            f"- Verified, waiting for dispatch: **{len(disp)}** ({rs(sum(r['value'] for r in disp))}) - **{len(ready)}** can be invoiced now, "
            f"{len(disp) - len(ready)} are waiting for finished stock."]
    oldest = rows[0]
    age = (ctx.today - date.fromisoformat(oldest["order_date"])).days
    recs = []
    if ver and ctx.can(P.ORDER_VERIFY):
        recs.append(f"Verify the {len(ver)} waiting orders - the oldest is {ver[0]['order_no']} from {nice_date(ver[0]['order_date'])}.")
    if ready and ctx.can("billing.edit"):
        recs.append(f"{len(ready)} orders are fully in stock: invoice and dispatch them on GST Billing.")
    if len(disp) > len(ready) and ctx.can("production.view"):
        recs.append("Orders waiting for stock are already counted in the production plan - plan batches for the short products.")
    table = (["Order", "Date", "Customer", "Status", "Value ₹", "Age (days)"],
             [[r["order_no"], r["order_date"], r["customer_name"], r["status"], r["value"], (ctx.today - date.fromisoformat(r["order_date"])).days]
              for r in rows[:15]])
    text.append(f"Oldest pending order: {oldest['order_no']} ({age} days).")
    return dict(text=text, table=table, recommendations=recs,
                links=[("Sales orders", link("orders.index")), ("GST Billing & Dispatch", link("billing.index")) if ctx.can("billing.view") else None])


def h_low_stock(ctx, u):
    rm_bal = T.rm_balances(ctx.con)
    rms = ctx.q("SELECT rm_id, rm_name, uom, reorder_level, reorder_qty FROM raw_materials ORDER BY rm_id")
    low_rm = [(r, rm_bal.get(r["rm_id"], 0)) for r in rms if rm_bal.get(r["rm_id"], 0) < r["reorder_level"]]
    fg, res = T.fg_balances(ctx.con), T.fg_reserved(ctx.con)
    prods = ctx.q("SELECT product_id, product_name, safety_stock FROM products ORDER BY product_id")
    low_fg = [(p, fg.get(p["product_id"], 0), fg.get(p["product_id"], 0) - res.get(p["product_id"], 0)) for p in prods
              if fg.get(p["product_id"], 0) < p["safety_stock"]]
    rows = [[r["rm_name"], "Raw material", round(b, 3), r["reorder_level"], r["uom"], "Below reorder level"] for r, b in low_rm]
    rows += [[p["product_name"], "Finished goods", st, p["safety_stock"], "packets", f"Below safety stock (free after orders: {free:,})"]
             for p, st, free in low_fg]
    if not rows:
        return dict(text=["Good news: **no item is below its reorder level or safety stock**."])
    text = [f"**{len(rows)} items are low**: {len(low_fg)} finished products below safety stock and {len(low_rm)} raw materials below reorder level."]
    if low_fg:
        worst = min(low_fg, key=lambda x: x[1] / max(x[0]["safety_stock"], 1))
        text.append(f"Most critical product: **{worst[0]['product_name']}** - {worst[1]:,} packets against a safety stock of {worst[0]['safety_stock']:,}.")
    recs = []
    if low_rm and ctx.can("purchases.view"):
        recs.append("Raise purchase orders for: " + ", ".join(r["rm_name"] for r, _ in low_rm[:6]) + ". Ask me *which raw materials should I purchase* for quantities.")
    if low_fg and ctx.can("production.view"):
        recs.append("Plan production for: " + ", ".join(p["product_name"] for p, _, _ in low_fg[:6]) + ".")
    return dict(text=text, table=(["Item", "Type", "In stock", "Level", "Unit", "Status"], rows), recommendations=recs,
                links=[("Inventory", link("inventory.index")), ("Production plan", link("production.index")) if ctx.can("production.view") else None])


def h_top_customers(ctx, u):
    f, a = ctx.cust_filter()
    pf, pa = ctx.prod_filter()
    base = "FROM invoice_items ii JOIN invoices i USING(invoice_no) JOIN customers c USING(customer_id) WHERE i.invoice_date BETWEEN ? AND ?" + f + pf
    start, end, label, note = resolve_period(ctx, u, "invoices", "SELECT COUNT(*) " + base, a + pa)
    s, e, n = start.isoformat(), end.isoformat(), u["top"]
    rows = ctx.q("SELECT c.customer_name, c.city, c.customer_type, COUNT(DISTINCT i.invoice_no) AS invoices, ROUND(SUM(ii.taxable_value),2) AS sales "
                 + base + " GROUP BY c.customer_id ORDER BY sales DESC", s, e, *a, *pa)
    text = [note] if note else []
    if not rows:
        text.append(f"No sales{ctx.where()} in **{label}**, so there are no top customers to show.")
        return dict(text=text)
    total = sum(r["sales"] for r in rows)
    top = rows[:n]
    share = round(sum(r["sales"] for r in top) * 100 / total, 1) if total else 0
    text.append(f"Top {len(top)} customers{ctx.where()} for **{label}** by sales before GST. "
                f"**{top[0]['customer_name']}** leads with **{rs(top[0]['sales'])}**.")
    text.append(f"Together the top {len(top)} bring **{share}%** of the {rs(total)} sold to {len(rows)} customers.")
    table = (["#", "Customer", "City", "Type", "Invoices", "Sales ₹", "Share %"],
             [[i, r["customer_name"], r["city"], r["customer_type"], r["invoices"], r["sales"], round(r["sales"] * 100 / total, 1)] for i, r in enumerate(top, 1)])
    recs = [f"Concentration risk: the top {len(top)} customers are {share}% of sales." ] if share >= 60 and len(rows) > len(top) else []
    chart = dict(type="hbar", title=f"Top {len(top)} customers - sales before GST", unit="₹", labels=[r["customer_name"] for r in top],
                 series=[dict(name="Sales", values=[r["sales"] for r in top])])
    return dict(text=text, table=table, chart=chart, recommendations=recs, period=(start, end))


def _ageing(ctx):
    f, a = ctx.cust_filter()
    t = ctx.today.isoformat()
    return ctx.q("SELECT c.customer_id, c.customer_name, c.city, c.phone IS NOT NULL AS has_phone, COUNT(*) AS invoices, SUM(i.balance_due) AS outstanding, "
                 "SUM(CASE WHEN i.due_date < ? THEN i.balance_due ELSE 0 END) AS overdue, MIN(i.due_date) AS oldest_due "
                 "FROM invoices i JOIN customers c USING(customer_id) WHERE i.balance_due > 0" + f +
                 " GROUP BY c.customer_id ORDER BY overdue DESC, outstanding DESC", t, *a)


def h_outstanding(ctx, u):
    rows = _ageing(ctx)
    who = " in your territory" if ctx.scope else ""
    if not rows:
        return dict(text=[f"Nothing is outstanding{who}: every invoice is paid."])
    out, od = sum(r["outstanding"] for r in rows), sum(r["overdue"] for r in rows)
    n_inv = sum(r["invoices"] for r in rows)
    t = ctx.today
    buckets = ctx.q("SELECT SUM(CASE WHEN julianday(?)-julianday(i.due_date) BETWEEN 1 AND 30 THEN i.balance_due ELSE 0 END), "
                    "SUM(CASE WHEN julianday(?)-julianday(i.due_date) BETWEEN 31 AND 60 THEN i.balance_due ELSE 0 END), "
                    "SUM(CASE WHEN julianday(?)-julianday(i.due_date) > 60 THEN i.balance_due ELSE 0 END) "
                    "FROM invoices i JOIN customers c USING(customer_id) WHERE i.balance_due > 0" + ctx.cust_filter()[0],
                    t.isoformat(), t.isoformat(), t.isoformat(), *ctx.cust_filter()[1])[0]
    who = ctx.where()
    text = [f"Customers{who} owe **{rs(out)}** on **{n_inv}** unpaid invoices. **{rs(od)}** of it is overdue "
            f"({round(od * 100 / out, 1) if out else 0}%) as on {nice_date(t.isoformat())}.",
            f"- 1-30 days overdue: {rs(buckets[0] or 0)}", f"- 31-60 days: {rs(buckets[1] or 0)}", f"- over 60 days: {rs(buckets[2] or 0)}"]
    top = rows[:u["top"] if u["top"] != 5 else 8]
    recs = [f"Follow up first with **{r['customer_name']}** ({r['city']}): {rs(r['overdue'])} overdue since {nice_date(r['oldest_due'])}."
            for r in rows[:3] if r["overdue"] > 0]
    table = (["Customer", "City", "Unpaid invoices", "Outstanding ₹", "Overdue ₹", "Oldest due"],
             [[r["customer_name"], r["city"], r["invoices"], r["outstanding"], r["overdue"], r["oldest_due"]] for r in top])
    chart = dict(type="bar", title="Outstanding by age", unit="₹", labels=["Not yet due", "1-30 days", "31-60 days", "Over 60 days"],
                 series=[dict(name="Outstanding", values=[round(out - od), round(buckets[0] or 0), round(buckets[1] or 0), round(buckets[2] or 0)])])
    return dict(text=text, table=table, chart=chart, recommendations=recs,
                links=[("Payments", link("payments.index")) if ctx.can("payments.view") else None,
                       ("Customer ageing report", link("reports.view", key="customer_ageing", asof=t.isoformat())) if ctx.can("reports.view") and ctx.can("payments.view") else None])


def h_customer_balance(ctx, u):
    cid = u["customer"]
    c = ctx.one("SELECT customer_id, customer_name, city, salesman_id, credit_limit, credit_days FROM customers WHERE customer_id=?", cid)
    if not c:
        return h_outstanding(ctx, u)
    if ctx.scope and c["salesman_id"] != ctx.scope:
        return dict(denied=True, text=[f"**{c['customer_name']}** is not in your territory, so I can't show their account."])
    rows = ctx.q("SELECT invoice_no, invoice_date, due_date, invoice_total, amount_paid, balance_due, payment_status FROM invoices "
                 "WHERE customer_id=? AND balance_due > 0 ORDER BY invoice_date", cid)
    if not rows:
        last = ctx.one("SELECT MAX(receipt_date) FROM customer_payments WHERE customer_id=?", cid)[0]
        return dict(text=[f"**{c['customer_name']}** ({c['city']}) owes nothing - all invoices are paid" + (f"; last payment on {nice_date(last)}." if last else ".")])
    bal = sum(r["balance_due"] for r in rows)
    od = [r for r in rows if r["due_date"] < ctx.today.isoformat()]
    text = [f"**{c['customer_name']}** ({c['city']}) owes **{rs(bal)}** on {len(rows)} invoices; **{rs(sum(r['balance_due'] for r in od))}** is overdue."]
    if c["credit_limit"]:
        text.append(f"Credit limit {rs(c['credit_limit'])} · {c['credit_days']} days credit.")
    else:
        text.append("Cash customer (no credit allowed).")
    recs = [f"Collect {rs(od[0]['balance_due'])} on {od[0]['invoice_no']} - overdue {(ctx.today - date.fromisoformat(od[0]['due_date'])).days} days."] if od else []
    table = (["Invoice", "Date", "Due", "Total ₹", "Paid ₹", "Balance ₹", "Status"],
             [[r["invoice_no"], r["invoice_date"], r["due_date"], r["invoice_total"], r["amount_paid"], r["balance_due"], r["payment_status"]] for r in rows])
    return dict(text=text, table=table, recommendations=recs,
                links=[("Customer", link("customers.detail", cid=cid)) if ctx.can("customers.view") else None])


def h_product_profit(ctx, u):
    months = C.months(ctx.con)
    month = u["start"].strftime("%Y-%m") if u["explicit_period"] and u["start"] else (months[0] if months else ctx.today.strftime("%Y-%m"))
    sheet = C.cost_sheet(ctx.con, month)
    ctx.rows += len(sheet["rows"])
    ctx.tables |= {"production_batches", "invoice_items", "expenses"}
    if not sheet["rows"]:
        return dict(text=[f"No completed production in {month}, so there is no cost sheet for it." + (f" The latest month with data is {months[0]}." if months else "")])
    rows = sheet["rows"]
    if u["products"]:
        rows = [r for r in rows if r["product_id"] in u["products"]] or rows
    best = max(rows, key=lambda r: r["margin_per_packet"])
    best_pct = max(rows, key=lambda r: r["margin_pct"])
    by_total = [r for r in rows if r["gross_margin_on_sales"] is not None]
    text = [f"Cost sheet for **{datetime.strptime(month, '%Y-%m').strftime('%B %Y')}** (actual material + manufacturing overhead per packet, at the list rate)."]
    if len(rows) == 1:
        r = rows[0]
        text.append(f"**{r['product_name']}** costs **₹ {r['cost_per_packet']:.2f}** a packet and sells at ₹ {r['selling_rate']:.2f}: "
                    f"margin **₹ {r['margin_per_packet']:.2f}** ({r['margin_pct']}%).")
    else:
        text.append(f"Highest profit per packet: **{best['product_name']}** - ₹ {best['margin_per_packet']:.2f} ({best['margin_pct']}%).")
        if best_pct is not best:
            text.append(f"Best margin %: **{best_pct['product_name']}** - {best_pct['margin_pct']}%.")
        if by_total:
            t = max(by_total, key=lambda r: r["gross_margin_on_sales"])
            text.append(f"Most total profit from sales this month: **{t['product_name']}** - {rs(t['gross_margin_on_sales'])} on {t['packets_sold']:,} packets sold.")
    loss = [r for r in rows if r["margin_per_packet"] < 0]
    recs = [f"**{r['product_name']}** sells below cost (₹ {r['cost_per_packet']:.2f} cost vs ₹ {r['selling_rate']:.2f} rate): review the price, "
            f"pack size or recipe." for r in loss]
    recs += sheet["warnings"]
    table = (["Product", "Cost/pkt ₹", "List rate ₹", "Margin/pkt ₹", "Margin %", "Sold (pkts)", "Gross margin on sales ₹"],
             [[r["product_name"], r["cost_per_packet"], r["selling_rate"], r["margin_per_packet"], r["margin_pct"], r["packets_sold"],
               r["gross_margin_on_sales"]] for r in sorted(rows, key=lambda r: -r["margin_per_packet"])])
    srt = sorted(rows, key=lambda r: -r["margin_per_packet"])
    chart = dict(type="hbar", title="Margin per packet (₹) - red = sold below cost", unit="₹", labels=[r["product_name"] for r in srt],
                 series=[dict(name="Margin per packet", values=[r["margin_per_packet"] for r in srt])], negative=True)
    return dict(text=text, table=table, chart=chart, recommendations=recs, links=[("Costing", link("costing.index", month=month))])


def h_purchase_recommendation(ctx, u):
    """Need = raw material for the production plan (open orders + safety stock - stock - work in progress) + reorder level
    - stock - quantity already on order. Suggest at least the material's reorder quantity."""
    plan = {p["product_id"]: p for p in T.production_plan(ctx.con)}
    need = {}
    for pid, p in plan.items():
        if p["suggested_batches"]:
            _, lines = T.bom_for(ctx.con, pid)
            for l in lines:
                need[l["rm_id"]] = need.get(l["rm_id"], 0) + l["qty_per_batch"] * p["suggested_batches"]
    bal = T.rm_balances(ctx.con)
    on_order = {r[0]: r[1] for r in ctx.q("SELECT i.rm_id, SUM(i.ordered_qty) FROM purchase_order_items i JOIN purchase_orders p USING(po_no) "
                                             "WHERE p.status='Ordered' GROUP BY i.rm_id")}
    last_rate = {r[0]: (r[1], r[2]) for r in ctx.q("SELECT i.rm_id, i.rate, p.po_date FROM purchase_order_items i JOIN purchase_orders p USING(po_no) "
                                                     "WHERE i.id IN (SELECT MAX(i2.id) FROM purchase_order_items i2 GROUP BY i2.rm_id)")}
    market = {r[0]: (r[1], r[2]) for r in ctx.q("SELECT rm_id, rate_per_uom, price_date FROM v_rm_cost_basis WHERE cost_basis='MARKET_REFERENCE'")}
    rows, total = [], 0
    for m in ctx.q("SELECT m.rm_id, m.rm_name, m.uom, m.reorder_level, m.reorder_qty, s.supplier_name, m.lead_time_days FROM raw_materials m "
                   "LEFT JOIN suppliers s ON s.supplier_id=m.default_supplier_id ORDER BY m.rm_id"):
        rid = m["rm_id"]
        short = need.get(rid, 0) + m["reorder_level"] - bal.get(rid, 0) - on_order.get(rid, 0)
        if short <= 0:
            continue
        qty = max(short, m["reorder_qty"] or 0)
        step = 1 if m["uom"] == "pcs" else 5
        qty = math.ceil(qty / step) * step
        rate = last_rate.get(rid, (None, None))[0]
        value = round(qty * rate, 0) if rate else None
        total += value or 0
        mk = market.get(rid)
        rows.append([m["rm_name"], m["uom"], round(bal.get(rid, 0), 3), round(need.get(rid, 0), 3), round(on_order.get(rid, 0), 3), qty,
                     m["supplier_name"], rate, value, f"₹ {mk[0]:.2f} ({nice_date(mk[1])})" if mk else "no real price", m["lead_time_days"]])
    if not rows:
        return dict(text=["Nothing needs to be bought now: stock plus open purchase orders covers the production plan and every reorder level."])
    rows.sort(key=lambda r: -(r[8] or 0))
    text = [f"**{len(rows)} raw materials should be purchased**, about **{rs(total)}** at the last purchase rates (before GST).",
            "Quantity = material for the production plan (open orders + safety stock) + reorder level - stock - already on order, "
            "rounded up and at least the usual reorder quantity."]
    recs = [f"Start with **{rows[0][0]}**: {rows[0][5]:,} {rows[0][1]} from {rows[0][6] or 'the usual supplier'} (lead time {rows[0][10]} days)."]
    if any(r[9] != "no real price" for r in rows):
        recs.append("Compare the last rates with the real Agmarknet references in the table before ordering.")
    table = (["Material", "Unit", "In stock", "Needed for plan", "On order", "Suggested qty", "Supplier", "Last rate ₹", "Est. value ₹",
              "Market reference", "Lead time (days)"], rows)
    return dict(text=text, table=table, recommendations=recs,
                links=[("New purchase order", link("purchases.new")) if ctx.can("purchases.edit") else ("Purchases", link("purchases.index"))])


def h_top_products(ctx, u):
    f, a = ctx.cust_filter()
    cnt = "SELECT COUNT(*) FROM invoices i JOIN customers c USING(customer_id) WHERE i.invoice_date BETWEEN ? AND ?" + f
    start, end, label, note = resolve_period(ctx, u, "invoices", cnt, a)
    rows = ctx.q("SELECT p.product_name, SUM(ii.qty_packets) AS pk, ROUND(SUM(ii.taxable_value),2) AS val, COUNT(DISTINCT i.customer_id) AS cust "
                 "FROM invoice_items ii JOIN invoices i USING(invoice_no) JOIN customers c USING(customer_id) JOIN products p ON p.product_id=ii.product_id "
                 "WHERE i.invoice_date BETWEEN ? AND ?" + f + " GROUP BY ii.product_id ORDER BY val DESC", start.isoformat(), end.isoformat(), *a)
    text = [note] if note else []
    if not rows:
        return dict(text=text + [f"No products were invoiced in **{label}**."])
    total = sum(r["val"] for r in rows)
    by_qty = max(rows, key=lambda r: r["pk"])
    text.append(f"Best seller{ctx.where()} for **{label}** by value: **{rows[0]['product_name']}** - {rs(rows[0]['val'])} "
                f"({round(rows[0]['val'] * 100 / total, 1)}% of sales).")
    if by_qty is not rows[0]:
        text.append(f"By packets, **{by_qty['product_name']}** moves the most: {by_qty['pk']:,} packets.")
    table = (["#", "Product", "Packets", "Sales ₹", "Share %", "Customers"],
             [[i, r["product_name"], r["pk"], r["val"], round(r["val"] * 100 / total, 1), r["cust"]] for i, r in enumerate(rows[:u["top"] if u["top"] != 5 else 8], 1)])
    chart = dict(type="hbar", title="Sales by product", unit="₹", labels=[r["product_name"] for r in rows], series=[dict(name="Sales", values=[r["val"] for r in rows])])
    return dict(text=text, table=table, chart=chart, period=(start, end))


def h_production_summary(ctx, u):
    pf, pa = ctx.prod_filter("b")
    cnt = "SELECT COUNT(*) FROM production_batches b WHERE b.actual_output_packets IS NOT NULL AND b.production_date BETWEEN ? AND ?" + pf
    start, end, label, note = resolve_period(ctx, u, "production", cnt, pa)
    s, e = start.isoformat(), end.isoformat()
    tot = ctx.one("SELECT COUNT(*), COALESCE(SUM(expected_output_packets),0), COALESCE(SUM(actual_output_packets),0), COALESCE(SUM(wastage_packets),0), "
                  "COALESCE(SUM(wastage_kg),0), COALESCE(SUM(CASE WHEN yield_pct < 90 THEN 1 ELSE 0 END),0) FROM production_batches b "
                  "WHERE b.actual_output_packets IS NOT NULL AND b.production_date BETWEEN ? AND ?" + pf, s, e, *pa)
    text = [note] if note else []
    if not tot[0]:
        return dict(text=text + [f"No batches were completed in **{label}** ({period_text(start, end)})."])
    y = round(tot[2] * 100 / tot[1], 2)
    text.append(f"**{label}**{ctx.where()}: {tot[0]} batches completed - **{tot[2]:,}** good packets of {tot[1]:,} expected, yield **{y}%**. "
                f"Wastage **{tot[3]:,} packets** ({tot[4]:.1f} kg).")
    rows = ctx.q("SELECT p.product_name, COUNT(*), SUM(b.actual_output_packets), SUM(b.wastage_packets), "
                 "ROUND(SUM(b.actual_output_packets)*100.0/SUM(b.expected_output_packets),2), SUM(CASE WHEN b.yield_pct < 90 THEN 1 ELSE 0 END) "
                 "FROM production_batches b JOIN products p USING(product_id) WHERE b.actual_output_packets IS NOT NULL AND b.production_date BETWEEN ? AND ?" + pf +
                 " GROUP BY b.product_id ORDER BY 4 DESC", s, e, *pa)
    worst = rows[0]
    text.append(f"Most wastage: **{worst[0]}** - {worst[3]:,} packets ({worst[4]}% yield).")
    recs = []
    if tot[5]:
        reasons = ctx.q("SELECT wastage_reason, COUNT(*) FROM production_batches b WHERE b.yield_pct < 90 AND b.production_date BETWEEN ? AND ?" + pf +
                        " GROUP BY wastage_reason ORDER BY 2 DESC", s, e, *pa)
        recs.append(f"{tot[5]} batches were below 90% yield. Main causes: " + ", ".join(f"{r[0]} ({r[1]})" for r in reasons[:3]) + ".")
    chart = dict(type="hbar", title="Wastage packets by product", unit="packets", labels=[r[0] for r in rows], series=[dict(name="Wastage", values=[r[3] for r in rows])])
    return dict(text=text, table=(["Product", "Batches", "Good packets", "Wastage pkts", "Yield %", "Low-yield batches"], [list(r) for r in rows]),
                chart=chart, recommendations=recs, links=[("Production batches report", link("reports.view", key="production_yield", start=s, end=e)) if ctx.can("reports.view") else None])


def h_gst_summary(ctx, u):
    cnt = "SELECT COUNT(*) FROM invoices i WHERE i.invoice_date BETWEEN ? AND ?"
    ctx.city, ctx.products = None, []                     # GST is filed for the whole company
    start, end, label, note = resolve_period(ctx, u, "invoices", cnt)
    s, e = start.isoformat(), end.isoformat()
    g = ctx.one("SELECT COALESCE(SUM(cgst),0), COALESCE(SUM(sgst),0), COALESCE(SUM(igst),0), COALESCE(SUM(taxable_value),0) FROM invoices WHERE invoice_date BETWEEN ? AND ?", s, e)
    itc = ctx.one("SELECT COALESCE(SUM(CASE WHEN itc_eligible='Yes' THEN cgst+sgst ELSE 0 END),0) FROM purchase_orders WHERE po_date BETWEEN ? AND ?", s, e)[0]
    out = g[0] + g[1] + g[2]
    text = [note] if note else []
    text.append(f"GST for **{label}**: output GST **{rs(out, 2)}** on sales of {rs(g[3], 2)} (CGST {rs(g[0], 2)}, SGST {rs(g[1], 2)}, IGST {rs(g[2], 2)}).")
    text.append(f"Input GST (ITC) on purchases: **{rs(itc, 2)}**. Net GST payable: **{rs(out - itc, 2)}**.")
    return dict(text=text, table=(["Item", "Amount ₹"], [["Output CGST", round(g[0], 2)], ["Output SGST", round(g[1], 2)], ["Output IGST", round(g[2], 2)],
                                                           ["Input GST (ITC)", round(itc, 2)], ["Net payable", round(out - itc, 2)]]),
                links=[("GST summary report", link("reports.view", key="gst_summary", start=s, end=e)) if ctx.can("reports.view") else None])


def h_item_stock(ctx, u):
    rows, text = [], []
    if u["products"]:
        fg, res = T.fg_balances(ctx.con), T.fg_reserved(ctx.con)
        for pid in u["products"][:4]:
            p = ctx.one("SELECT product_name, safety_stock FROM products WHERE product_id=?", pid)
            st = fg.get(pid, 0)
            r = res.get(pid, 0)
            rows.append([p["product_name"], f"{st:,} packets", f"{r:,} needed for verified orders", f"safety {p['safety_stock']:,}",
                         "LOW" if st < p["safety_stock"] else "OK"])
            text.append(f"**{p['product_name']}**: {st:,} packets in stock; verified orders need {r:,}" +
                        (f" - short by **{r - st:,}**." if r > st else "."))
    if u["materials"]:
        bal, rates = T.rm_balances(ctx.con), T.rm_avg_rates(ctx.con)
        for rid in u["materials"][:4]:
            m = ctx.one("SELECT rm_name, uom, reorder_level FROM raw_materials WHERE rm_id=?", rid)
            b = bal.get(rid, 0)
            rows.append([m["rm_name"], f"{b:,.3f} {m['uom']}", f"worth {rs(b * rates.get(rid, 0))}", f"reorder at {m['reorder_level']:g}",
                         "LOW" if b < m["reorder_level"] else "OK"])
            text.append(f"**{m['rm_name']}**: {b:,.3f} {m['uom']} in stock (reorder level {m['reorder_level']:g}).")
    return dict(text=text, table=(["Item", "Stock", "Detail", "Level", "Status"], rows), links=[("Inventory", link("inventory.index"))])


def h_supplier_payables(ctx, u):
    rows = ctx.q("SELECT s.supplier_name, COUNT(*), SUM(p.total_amount), SUM(CASE WHEN p.due_date < ? THEN p.total_amount ELSE 0 END), MIN(p.due_date) "
                 "FROM purchase_orders p JOIN suppliers s USING(supplier_id) WHERE p.status='Received' AND p.payment_status='Unpaid' "
                 "GROUP BY s.supplier_id ORDER BY 3 DESC", ctx.today.isoformat())
    if not rows:
        return dict(text=["Every received purchase order is paid - nothing is due to suppliers."])
    tot, od = sum(r[2] for r in rows), sum(r[3] for r in rows)
    text = [f"We owe suppliers **{rs(tot)}** on {sum(r[1] for r in rows)} received purchase orders; **{rs(od)}** is past its due date."]
    recs = [f"Pay **{rows[0][0]}** first - {rs(rows[0][3])} overdue since {nice_date(rows[0][4])}."] if rows[0][3] else []
    return dict(text=text, table=(["Supplier", "POs", "Amount ₹", "Overdue ₹", "Earliest due"], [list(r) for r in rows]), recommendations=recs,
                links=[("Purchases", link("purchases.index"))])


def _d(x):
    return x.strftime("%d-%b") if x else "-"


def h_sales_forecast(ctx, u):
    fc = F.demand_forecast(ctx.con)
    ctx.tables |= {"sales_orders", "sales_order_items", "products"}
    data, prods = fc["data"], fc["products"]
    ctx.rows += sum(len(f.get("history") or []) for f in prods.values())
    if not data["weeks"]:
        return dict(text=["There are no sales orders yet, so there is nothing to forecast from."])
    chosen = [prods[p] for p in (u["products"] or []) if p in prods]
    w0, w1 = data["weeks"][0][0], data["weeks"][-1][1]
    facts = [f"Demand history: **{len(data['weeks'])} complete weeks** of orders, {_d(w0)} to {nice_date(w1.isoformat())} (cancelled orders excluded)."]
    if data["gap_note"]:
        facts.append(data["gap_note"])
    if (ctx.today - w1).days > 7:
        facts.append(f"The latest complete week ends {nice_date(w1.isoformat())}, so the forecast starts there - not from today.")
    preds, recs = [], []
    if chosen:
        rows, f = [], None
        for f in chosen:
            if not f["ok"]:
                preds.append(f"**{f['product_name']}**: {f['reason']}"); continue
            facts.append(f"**{f['product_name']}**: {f['recent']:,} packets ordered in the last 4 weeks.")
            preds.append(f"**{f['product_name']}** - next 4 weeks ({_d(f['weeks'][0][0])} to {_d(f['weeks'][-1][1])}): **{f['total']:,} packets** "
                         f"(80% range {f['total_low']:,}-{f['total_high']:,}), about {rs(f['total'] * f['rate'])} at the list rate.")
            preds.append(f"Tested on {_d(f['test_weeks'][0][0])}-{_d(f['test_weeks'][-1][1])}: **{f['accuracy']}% accurate** with {f['model_name'].lower()} "
                         f"(repeating last week would have been {max(0, round(100 - f['naive_wape'], 1))}%).")
        sel = [c for c in chosen if c["ok"]]
        if not sel:
            return dict(text=facts, predictions=preds)
        f = sel[0]
        hist, label_w = f["history"], data["weeks"]
        chart = _forecast_chart(f"{f['product_name']} - weekly packets ordered", label_w, hist, f)
        table = None
    else:
        t = fc["total"]
        ok = [f for f in prods.values() if f["ok"]]
        recent = sum(f["recent"] for f in ok)
        facts.append(f"Last 4 weeks: **{recent:,} packets** ordered across all products.")
        preds.append(f"Next 4 weeks ({_d(ok[0]['weeks'][0][0])} to {_d(ok[0]['weeks'][-1][1])}): **{sum(f['total'] for f in ok):,} packets** "
                     f"(range {sum(f['total_low'] for f in ok):,}-{sum(f['total_high'] for f in ok):,}), about **{rs(t['value'])}** at list rates "
                     f"(range {rs(t['value_low'])}-{rs(t['value_high'])}).")
        preds.append(f"Tested on the last 4 known weeks: **{t['accuracy']}% accurate overall** (each product uses the model that tested best for it).")
        rows = sorted(ok, key=lambda f: -f["total"] * f["rate"])
        table = (["Product", "Model", "Tested accuracy %", "Last 4 weeks", "Forecast next 4 weeks", "80% range", "Change %"],
                 [[f["product_name"], f["model_name"], f["accuracy"], f["recent"], f["total"], f"{f['total_low']:,}-{f['total_high']:,}", f["trend_pct"]]
                  for f in rows])
        chart = _forecast_chart("All products - weekly packets ordered", data["weeks"], t["history"],
                                dict(point=t["point"], low=t["low"], high=t["high"], weeks=ok[0]["weeks"]))
        weak = [f["product_name"] for f in ok if f["accuracy"] < 60]
        if weak:
            recs.append("Treat these forecasts with caution (under 60% tested accuracy): " + ", ".join(weak) + ".")
        f = None
    for g in ([f] if chosen and f else [x for x in prods.values() if x["ok"]]):
        if g["trend_pct"] is not None and g["trend_pct"] >= 15 and g["accuracy"] >= 60:
            batches = math.ceil(max(g["total"] - g["recent"], 0) / (g["batch"] or 300)) if g["batch"] else None
            recs.append(f"Demand for **{g['product_name']}** is forecast {g['trend_pct']}% higher than the last 4 weeks - plan about "
                        f"{batches} extra batches." if batches else f"Plan extra production of {g['product_name']}.")
    recs.append(f"Only {len(data['weeks'])} weeks of history: festival peaks and other seasonal patterns cannot be learnt yet, "
                "so plan with the range, not only the middle value.")
    return dict(text=facts, predictions=preds, recommendations=recs, table=table, chart=chart,
                basis="Forecast tested before use: each model predicted the last 4 known weeks from the weeks before them.",
                links=[("Forecast screen", link("forecast.index"))])


def _forecast_chart(title, weeks, history, f):
    labels = [w[0].strftime("%d-%b") for w in weeks] + [w[0].strftime("%d-%b") for w in f["weeks"]]
    n, h = len(weeks), len(f["weeks"])
    return dict(type="line", title=title + " (actual, then forecast with 80% range)", unit="packets", labels=labels,
                series=[dict(name="Actual", values=list(history) + [None] * h),
                        dict(name="Forecast", values=[None] * (n - 1) + [history[-1]] + list(f["point"]), style="dashed")],
                band=dict(low=[None] * n + list(f["low"]), high=[None] * n + list(f["high"])))


def h_inventory_forecast(ctx, u):
    inv = F.inventory_forecast(ctx.con, ctx.today)
    ctx.tables |= {"sales_orders", "sales_order_items", "bom_lines", "raw_material_stock_ledger", "purchase_orders"}
    rows = inv["rows"]
    ctx.rows += len(rows)
    if u["materials"]:
        rows = [r for r in rows if r["rm_id"] in u["materials"]] or rows
    fc_ok = [f for f in inv["forecast"]["products"].values() if f["ok"]]
    if not fc_ok:
        return dict(text=["There is not enough order history to predict material use yet."])
    acc = inv["forecast"]["total"]["accuracy"]
    facts, preds, recs = [], [], []
    short = [r for r in rows if r["status"] == "SHORT NOW"]
    single = len(rows) == 1 or (u["materials"] and len(rows) <= 3)
    for r in (rows if single else []):
        facts.append(f"**{r['rm_name']}**: {r['stock']:,.3f} {r['uom']} in stock, {r['on_order']:,.3f} on order; verified orders already need "
                     f"{r['backlog_need']:,.3f} {r['uom']} for production.")
        if r["status"] == "SHORT NOW":
            preds.append(f"**{r['rm_name']}** is already short for the current order backlog - it runs out as soon as those orders are produced.")
        elif r["days_cover"] is not None:
            preds.append(f"**{r['rm_name']}** lasts about **{r['days_cover']:g} days** at the forecast usage of {r['daily']:,.2f} {r['uom']}/day "
                         f"(range {r['days_worst']:g}-{r['days_best']:g} days) - expected to run out around **{nice_date(r['runout'].isoformat())}**.")
        if r["buy"]:
            recs.append(f"Order **{r['buy']:,} {r['uom']}** of {r['rm_name']} by **{nice_date(r['order_by'].isoformat())}** (supplier lead time {r['lead']} day{'s' if r['lead'] != 1 else ''}).")
    if not single:
        facts.append(f"Stock and open purchase orders for {len(rows)} materials are ledger figures; the material already needed for verified orders "
                     "comes from the production plan and the BOM.")
        preds.append(f"Using the demand forecast (tested accuracy {acc}%), **{len(short)} materials are already short** for the order backlog and "
                     f"**{sum(1 for r in rows if r['status'] in ('ORDER NOW', 'ORDER SOON'))} more** run out within their lead time or the next week.")
        for r in [r for r in rows if r["status"] != "OK"][:4]:
            recs.append(f"{r['rm_name']}: order {r['buy']:,} {r['uom']} by {nice_date(r['order_by'].isoformat())}" + (" - already short." if r["status"] == "SHORT NOW" else "."))
    preds.append(f"Material use comes from the sales forecast (tested accuracy {acc}%) x the BOM quantity per packet; the range uses the forecast's 80% range.")
    table = (["Material", "Stock", "On order", "Needed for backlog", "Forecast use/day", "Days of cover", "Range (days)", "Runs out", "Order by", "Status", "Suggested buy"],
             [[r["rm_name"], r["stock"], r["on_order"], r["backlog_need"], r["daily"], r["days_cover"], f"{r['days_worst']}-{r['days_best']}" if r['days_worst'] is not None else "-",
               r["runout"].isoformat() if r["runout"] else "-", r["order_by"].isoformat() if r["order_by"] else "-", r["status"], r["buy"]] for r in rows])
    top = rows[:12]
    chart = None if single else dict(type="hbar", title="Days of stock left at the forecast usage (red = order now)", unit="days", labels=[r["rm_name"] for r in top],
                                     series=[dict(name="Days of cover", values=[min(r["days_cover"] or 0, 60) for r in top])], alert=[r["status"] != "OK" for r in top])
    return dict(text=facts, predictions=preds, recommendations=recs, table=table, chart=chart,
                basis="Prediction = tested sales forecast x BOM; stock and orders are verified ledger figures.",
                links=[("Forecast screen", link("forecast.index")), ("New purchase order", link("purchases.new")) if ctx.can("purchases.edit") else None])


def h_business_overview(ctx, u):
    parts, recs, rows = [], [], []
    plain = dict(u, explicit_period=False, top=5)
    for intent, fn in (("sales_summary", h_sales_summary), ("pending_orders", h_pending_orders), ("outstanding", h_outstanding),
                       ("low_stock", h_low_stock), ("production_summary", h_production_summary), ("product_profit", h_product_profit)):
        if permitted(ctx.role, intent):
            r = fn(ctx, plain)
            texts = [t for t in r.get("text", []) if t and not t.startswith("Nothing recorded") and not t.startswith("Cost sheet for")]
            first = texts[0] if texts else None
            if first:
                parts.append(f"- **{INTENTS[intent]['title']}:** " + first)
            recs += r.get("recommendations", [])[:1]
    if not parts:
        return dict(text=["Your role has no business summaries to show."])
    return dict(text=["Here is a quick overview from the BIZORA database" + (" (your territory)" if ctx.scope else "") + ":"] + parts, recommendations=recs[:4])


HANDLERS = {k[2:]: v for k, v in globals().items() if k.startswith("h_")}

# ============================================================================== conversation-level replies (no data read)
ROLE_NAMES = {P.ADMIN: "Admin", P.SALESMAN: "Salesman", P.PRODUCTION: "Production Manager", P.STORE: "Store Keeper", P.ACCOUNTANT: "Accountant",
              P.AUDITOR: "Auditor"}
WRITE_SCREENS = [(r"\border|so-\d", "orders.index", "Sales Orders", "orders.view"), (r"invoice|dispatch", "billing.index", "GST Billing & Dispatch", "billing.view"),
                 (r"pay|receipt", "payments.index", "Payments", "payments.view"), (r"batch|production", "production.index", "Production", "production.view"),
                 (r"purchase|po-\d|grn", "purchases.index", "Purchases", "purchases.view"), (r"stock|count|adjust", "inventory.index", "Inventory", "inventory.view"),
                 (r"customer", "customers.index", "Customers", "customers.view"), (r"user|role", "admin.users", "Users & Access", P.ADMIN_USERS)]


def fixed_reply(ctx, u):
    i = u["intent"]
    if i == "write_request":
        target = next(((ep, name, perm) for pat, ep, name, perm in WRITE_SCREENS if re.search(pat, u["text"], re.I)), None)
        txt = ["I'm a **read-only** assistant: I can't create, change, approve or delete anything. Every change in BIZORA goes through its screen, "
               "with its business rules, your role's permission and the audit trail."]
        links = []
        if target:
            ep, name, perm = target
            if ctx.can(perm):
                txt.append(f"You can do this on **{name}**.")
                links = [(name, link(ep))]
            else:
                txt.append(f"This is done on **{name}** by a role that has access to it - yours does not.")
        return "blocked", dict(text=txt, links=links)
    if i == "raw_sql":
        return "blocked", dict(text=["I don't run SQL typed into the chat. Ask in plain English - for example *who are my top 5 customers?* - "
                                     "and I'll use my own checked, read-only queries."])
    if i == "sensitive":
        return "blocked", dict(text=["I can't share passwords, keys, account numbers or other security details - they are not available to me at all.",
                                     "Admins manage sign-ins on **Users & Access**." if ctx.can(P.ADMIN_USERS) else "Ask an Admin if you need access changed."])
    if i == "greeting":
        return "answered", dict(text=[f"Hello {ctx.user['full_name'].split()[0]}! I answer questions from BIZORA's own data - sales, orders, stock, "
                                      "customers, payments, profit, production, GST and purchasing - limited to what your role can see."])
    if i == "thanks":
        return "answered", dict(text=["You're welcome! Ask me anything else about the business."])
    if i == "help":
        ex = examples_for(ctx.role)
        return "answered", dict(text=[f"As **{ROLE_NAMES.get(ctx.role, ctx.role)}** you can ask me, for example:"] + [f"- {e}" for e in ex] +
                                ["I understand periods like *today*, *last week*, *this month*, *October* or *last 30 days*, and names of products, "
                                 "raw materials and customers."])
    # unknown
    alts = [a for a, p in u["alternatives"] if p >= 0.15 and permitted(ctx.role, a) and a in INTENTS]
    txt = ["I'm not sure I understood that. I only answer questions about BIZORA's business data - I don't guess or use outside information."]
    if alts:
        txt.append("Did you mean one of the suggestions below?")
    return "unknown", dict(text=txt, suggest=[INTENTS[a]["example"] for a in alts])


# ============================================================================== main entry
def answer(con, user, question, today=None, context=None):
    """Returns (outcome, response dict). Never writes; `con` must be the read-only connection.
    `context` = the previous answered question in this conversation, for follow-ups."""
    t0 = time.perf_counter()
    ctx = Ctx(con, user, today)
    products = [(r[0], r[1]) for r in con.execute("SELECT product_id, product_name FROM products")]
    materials = [(r[0], r[1]) for r in con.execute("SELECT rm_id, rm_name FROM raw_materials")]
    scope_sql, scope_args = ("SELECT customer_id, customer_name, city FROM customers WHERE salesman_id=?", (ctx.scope,)) if ctx.scope else \
        ("SELECT customer_id, customer_name, city FROM customers", ())
    custs = con.execute(scope_sql, scope_args).fetchall()
    customers = [(r[0], r[1]) for r in con.execute("SELECT customer_id, customer_name FROM customers")]
    own_cities = {r[2] for r in custs if r[2]}
    all_cities = sorted({r[0] for r in con.execute("SELECT DISTINCT city FROM customers") if r[0]})
    u = nlp.understand(question, ctx.today, products, materials, customers, all_cities, context)
    ctx.city, ctx.products = u.get("city"), list(u.get("products") or [])
    intent = u["intent"]
    outside = ctx.scope and ctx.city and ctx.city not in own_cities
    if intent in HANDLERS and outside:
        outcome, resp = "denied", dict(text=[f"**{ctx.city}** is not in your territory (none of your customers are there), so I can't show figures for it."],
                                       suggest=examples_for(ctx.role)[:3])
        u["city"] = ctx.city = None
    elif intent in HANDLERS:
        if not permitted(ctx.role, intent):
            outcome = "denied"
            resp = dict(text=[f"Your role (**{ROLE_NAMES.get(ctx.role, ctx.role)}**) can't view **{INTENTS[intent]['title']}**, "
                              "so I can't answer that. The same rule applies on the screens."],
                        suggest=examples_for(ctx.role)[:3])
        else:
            try:
                resp = HANDLERS[intent](ctx, u)
                outcome = "denied" if resp.pop("denied", False) else "answered"
            except QueryRejected as e:                      # should never happen - templates are validated in the tests
                outcome, resp = "error", dict(text=[f"I stopped a query that failed the safety check ({e})."])
    else:
        outcome, resp = fixed_reply(ctx, u)
    resp.setdefault("text", [])
    resp["links"] = [l for l in resp.get("links", []) if l and l[1]]
    resp.setdefault("recommendations", [])
    if "suggest" not in resp:
        resp["suggest"] = suggestions(ctx.role, intent) if outcome == "answered" else examples_for(ctx.role)[:3]
    if resp.get("table"):
        cols, rows = resp["table"]
        resp["table"] = dict(cols=cols, rows=[[c if not isinstance(c, float) else round(c, 2) for c in r] for r in rows])
    per = resp.pop("period", None)
    resp.setdefault("predictions", [])
    resp["kind"] = "data" if outcome == "answered" and intent in HANDLERS else "message"
    scope = (f"territory {ctx.scope}" if ctx.scope else "whole company") + (f" · city {ctx.city}" if ctx.city else "")
    resp["meta"] = dict(intent=intent, intent_title=INTENTS.get(intent, {}).get("title", intent.replace("_", " ")), confidence=u["confidence"],
                        period=period_text(*per) if per else (u["period"] and period_text(u["start"], u["end"])),
                        scope=scope, tables=sorted(ctx.tables), rows=ctx.rows, elapsed_ms=round((time.perf_counter() - t0) * 1000),
                        as_of=datetime.now().strftime("%d-%b-%Y %H:%M"), language=u.get("language", "english"),
                        interpreted=u["text"] if u.get("normalised") else None, followup=u.get("followup"),
                        basis=resp.pop("basis", None),
                        context=nlp.context_of(u) if outcome == "answered" and intent in HANDLERS else None)
    if per:
        if resp["meta"]["context"]:
            resp["meta"]["context"].update(start=per[0].isoformat(), end=per[1].isoformat(), explicit_period=True,
                                           period=resp["meta"]["context"].get("period") or period_text(*per))
    return outcome, resp


def last_context(con, user_id, conv_id):
    """Context of the last answered question in this user's conversation (for follow-ups)."""
    if not conv_id:
        return None
    r = con.execute("SELECT m.response_json FROM assistant_messages m JOIN assistant_conversations c ON c.id=m.conversation_id "
                    "WHERE m.conversation_id=? AND c.user_id=? AND m.outcome='answered' ORDER BY m.id DESC LIMIT 1", (conv_id, user_id)).fetchone()
    if not r:
        return None
    try:
        return json.loads(r[0]).get("meta", {}).get("context")
    except ValueError:
        return None


# ============================================================================== history / audit (write connection)
def conversations(con, user_id, limit=30):
    return con.execute("SELECT c.*, (SELECT COUNT(*) FROM assistant_messages m WHERE m.conversation_id=c.id) AS n FROM assistant_conversations c "
                       "WHERE c.user_id=? ORDER BY c.updated_at DESC, c.id DESC LIMIT ?", (user_id, limit)).fetchall()


def conversation(con, user_id, conv_id):
    c = con.execute("SELECT * FROM assistant_conversations WHERE id=? AND user_id=?", (conv_id, user_id)).fetchone()
    if not c:
        return None, []
    msgs = con.execute("SELECT id, created_at, question, outcome, response_json FROM assistant_messages WHERE conversation_id=? ORDER BY id",
                       (conv_id,)).fetchall()
    return c, [dict(id=m["id"], at=m["created_at"], question=m["question"], outcome=m["outcome"], response=json.loads(m["response_json"])) for m in msgs]


def save(wcon, user, conv_id, question, outcome, resp):
    now = T.now_str()
    with T.tx(wcon):
        if conv_id:
            ok = wcon.execute("SELECT 1 FROM assistant_conversations WHERE id=? AND user_id=?", (conv_id, user["user_id"])).fetchone()
            if not ok:
                conv_id = None
        if not conv_id:
            title = question.strip()[:60] or "New chat"
            cur = wcon.execute("INSERT INTO assistant_conversations (user_id, title, created_at, updated_at) VALUES (?,?,?,?)",
                               (user["user_id"], title, now, now))
            conv_id = cur.lastrowid
        else:
            wcon.execute("UPDATE assistant_conversations SET updated_at=? WHERE id=?", (now, conv_id))
        m = resp["meta"]
        cur = wcon.execute("INSERT INTO assistant_messages (conversation_id, created_at, user_id, username, role, question, intent, confidence, outcome, "
                           "rows_returned, elapsed_ms, response_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                           (conv_id, now, user["user_id"], user["username"], user["role"], question[:500], m["intent"], m["confidence"], outcome,
                            m["rows"], m["elapsed_ms"], json.dumps(resp, default=str)))
    return conv_id, cur.lastrowid
