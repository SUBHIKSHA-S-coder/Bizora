"""Dashboard data. Every number comes from a SQL query on the existing records through a
READ-ONLY connection. Sections are included only when the user's role has the permission, and
a salesman's sales/receivable figures are limited to his own territory - all decided here on the
server, not in the browser."""
from datetime import date, datetime, timedelta
from . import permissions as P
from .db import table_exists

LOW_YIELD_PCT = 90.0


def _latest_activity_date(con):
    r = con.execute("SELECT MAX(d) FROM (SELECT MAX(order_date) d FROM sales_orders UNION ALL SELECT MAX(invoice_date) FROM invoices "
                    "UNION ALL SELECT MAX(production_date) FROM production_batches)").fetchone()[0]
    return r or date.today().isoformat()


def _period(con, start, end):
    latest = _latest_activity_date(con)
    def ok(s):
        try:
            return date.fromisoformat(s)
        except (TypeError, ValueError):
            return None
    e = ok(end) or date.fromisoformat(latest)
    s = ok(start) or e - timedelta(days=29)
    if s > e or (e - s).days > 366:
        s = e - timedelta(days=29)
    return s.isoformat(), e.isoformat(), latest, not bool(ok(end))


def _scope(user):
    return user["salesman_id"] if user["role"] in P.SCOPED_ROLES else None


# ----------------------------------------------------------------- sales
def sales(con, start, end, sm):
    f, a = (" AND o.salesman_id = ?", [sm]) if sm else ("", [])
    inv = con.execute("SELECT COUNT(*), COALESCE(SUM(i.taxable_value),0), COALESCE(SUM(i.invoice_total),0), "
                      "COALESCE(SUM(i.cgst),0), COALESCE(SUM(i.sgst),0), COALESCE(SUM(i.igst),0) "
                      "FROM invoices i JOIN sales_orders o USING(order_no) WHERE i.invoice_date BETWEEN ? AND ?" + f,
                      [start, end] + a).fetchone()
    orders = con.execute("SELECT COUNT(*), COALESCE(SUM(CASE WHEN o.status='Cancelled' THEN 1 ELSE 0 END),0) FROM sales_orders o "
                         "WHERE o.order_date BETWEEN ? AND ?" + f, [start, end] + a).fetchone()
    value = con.execute("SELECT COALESCE(SUM(i.line_amount),0) FROM sales_order_items i JOIN sales_orders o USING(order_no) "
                        "WHERE o.status <> 'Cancelled' AND o.order_date BETWEEN ? AND ?" + f, [start, end] + a).fetchone()[0]
    open_now = con.execute("SELECT COUNT(*) FROM sales_orders o WHERE o.status IN ('Pending Dispatch','Pending Verification')" + f, a).fetchone()[0]
    status = [dict(status=r[0], count=r[1]) for r in con.execute(
        "SELECT o.status, COUNT(*) FROM sales_orders o WHERE o.order_date BETWEEN ? AND ?" + f + " GROUP BY o.status ORDER BY COUNT(*) DESC",
        [start, end] + a)]
    by_day_sales = dict(con.execute("SELECT i.invoice_date, SUM(i.taxable_value) FROM invoices i JOIN sales_orders o USING(order_no) "
                                    "WHERE i.invoice_date BETWEEN ? AND ?" + f + " GROUP BY i.invoice_date", [start, end] + a).fetchall())
    by_day_orders = dict(con.execute("SELECT o.order_date, COUNT(*) FROM sales_orders o WHERE o.order_date BETWEEN ? AND ?" + f +
                                     " GROUP BY o.order_date", [start, end] + a).fetchall())
    days, d = [], date.fromisoformat(start)
    while d <= date.fromisoformat(end):
        days.append(d.isoformat()); d += timedelta(days=1)
    top = [dict(product=r[0], packets=r[1], value=round(r[2], 2)) for r in con.execute(
        "SELECT p.product_name, SUM(ii.qty_packets), SUM(ii.taxable_value) FROM invoice_items ii JOIN invoices i USING(invoice_no) "
        "JOIN sales_orders o USING(order_no) JOIN products p USING(product_id) WHERE i.invoice_date BETWEEN ? AND ?" + f +
        " GROUP BY ii.product_id ORDER BY 3 DESC LIMIT 5", [start, end] + a)]
    return dict(invoices=inv[0], taxable=round(inv[1], 2), invoice_total=round(inv[2], 2), cgst=round(inv[3], 2), sgst=round(inv[4], 2),
                igst=round(inv[5], 2), gst=round(inv[3] + inv[4] + inv[5], 2), orders=orders[0], cancelled=orders[1],
                order_value=round(value, 2), open_orders=open_now, status=status, top_products=top,
                trend=dict(days=days, sales=[round(by_day_sales.get(x, 0), 2) for x in days], orders=[by_day_orders.get(x, 0) for x in days]))


def recent_orders(con, sm, limit=8):
    f, a = (" WHERE o.salesman_id = ?", [sm]) if sm else ("", [])
    return [dict(r) for r in con.execute(
        "SELECT o.order_no, o.order_date, o.order_time, c.customer_name, c.city, o.channel, o.status, "
        "(SELECT ROUND(SUM(line_amount),2) FROM sales_order_items i WHERE i.order_no = o.order_no) AS value "
        "FROM sales_orders o JOIN customers c USING(customer_id)" + f +
        " ORDER BY o.order_date DESC, o.order_time DESC, o.order_no DESC LIMIT ?", a + [limit])]


# ----------------------------------------------------------------- production
def production(con, start, end):
    t = con.execute("SELECT COUNT(*), COALESCE(SUM(expected_output_packets),0), COALESCE(SUM(actual_output_packets),0), "
                    "COALESCE(SUM(wastage_packets),0), COALESCE(SUM(wastage_kg),0), COALESCE(SUM(material_cost),0), "
                    "COALESCE(SUM(CASE WHEN yield_pct < ? THEN 1 ELSE 0 END),0) FROM production_batches "
                    "WHERE production_date BETWEEN ? AND ? AND actual_output_packets IS NOT NULL", (LOW_YIELD_PCT, start, end)).fetchone()
    by_product = [dict(product=r[0], output=r[1], wastage=r[2], yield_pct=r[3]) for r in con.execute(
        "SELECT p.product_name, SUM(b.actual_output_packets), SUM(b.wastage_packets), "
        "ROUND(SUM(b.actual_output_packets) * 100.0 / SUM(b.expected_output_packets), 2) FROM production_batches b "
        "JOIN products p USING(product_id) WHERE b.production_date BETWEEN ? AND ? AND b.actual_output_packets IS NOT NULL "
        "GROUP BY b.product_id ORDER BY b.product_id", (start, end))]
    recent = [dict(r) for r in con.execute(
        "SELECT b.batch_no, b.production_date, p.product_name, b.expected_output_packets, b.actual_output_packets, "
        "b.wastage_packets, b.yield_pct, b.wastage_reason FROM production_batches b JOIN products p USING(product_id) "
        "WHERE b.actual_output_packets IS NOT NULL ORDER BY b.production_date DESC, b.batch_no DESC LIMIT 8")]
    return dict(batches=t[0], expected=t[1], output=t[2], wastage=t[3], wastage_kg=round(t[4], 2), material_cost=round(t[5], 2),
                low_yield=t[6], yield_pct=round(t[2] * 100.0 / t[1], 2) if t[1] else 0.0,
                material_cost_per_packet=round(t[5] / t[2], 2) if t[2] else 0.0, by_product=by_product, recent=recent)


# ----------------------------------------------------------------- inventory
def _rm_avg_rates(con):
    """Weighted-average rate per raw material, replayed from the stock ledger (read only)."""
    rates = {r[0]: r[1] for r in con.execute("SELECT rm_id, std_rate FROM raw_materials")}
    for rm, qin, qout, rate, bal in con.execute("SELECT rm_id, qty_in, qty_out, rate, balance_qty FROM raw_material_stock_ledger ORDER BY id"):
        if qin and qin > 0 and bal and bal > 0:
            before = bal - qin + (qout or 0)
            rates[rm] = (max(before, 0) * rates.get(rm, rate) + qin * rate) / bal
    return rates


def inventory(con):
    bal = dict(con.execute("SELECT rm_id, balance_qty FROM raw_material_stock_ledger WHERE id IN "
                           "(SELECT MAX(id) FROM raw_material_stock_ledger GROUP BY rm_id)").fetchall())
    on_order = dict(con.execute("SELECT i.rm_id, SUM(i.ordered_qty - COALESCE(i.received_qty,0)) FROM purchase_order_items i "
                                "JOIN purchase_orders p USING(po_no) WHERE p.status = 'Ordered' GROUP BY i.rm_id").fetchall())
    rates = _rm_avg_rates(con)
    value = sum(bal.get(k, 0) * rates.get(k, 0) for k in bal)
    rm_alerts = []
    for m in con.execute("SELECT rm_id, rm_name, uom, reorder_level, reorder_qty, category FROM raw_materials ORDER BY rm_id"):
        b = bal.get(m["rm_id"], 0)
        if b < m["reorder_level"]:
            rm_alerts.append(dict(rm_id=m["rm_id"], name=m["rm_name"], uom=m["uom"], balance=round(b, 3), reorder_level=m["reorder_level"],
                                  on_order=round(on_order.get(m["rm_id"], 0), 3), cover_pct=round(b * 100.0 / m["reorder_level"], 1),
                                  severity="Critical" if b < m["reorder_level"] * 0.5 else "Low"))
    fg = dict(con.execute("SELECT product_id, balance_qty FROM finished_goods_stock_ledger WHERE id IN "
                          "(SELECT MAX(id) FROM finished_goods_stock_ledger GROUP BY product_id)").fetchall())
    reserved = dict(con.execute("SELECT i.product_id, SUM(i.qty_packets) FROM sales_order_items i JOIN sales_orders o USING(order_no) "
                                "WHERE o.status = 'Pending Dispatch' GROUP BY i.product_id").fetchall())
    fg_alerts = []
    for p in con.execute("SELECT product_id, product_name, safety_stock FROM products ORDER BY product_id"):
        stock, res = fg.get(p["product_id"], 0), reserved.get(p["product_id"], 0)
        free = stock - res
        if free < p["safety_stock"]:
            fg_alerts.append(dict(product_id=p["product_id"], name=p["product_name"], in_stock=stock, reserved=res, free=free,
                                  safety_stock=p["safety_stock"], severity="Critical" if free < 0 else "Low"))
    return dict(rm_value=round(value, 2), rm_items=len(bal), rm_alerts=rm_alerts, fg_alerts=fg_alerts,
                fg_packets=sum(fg.values()), open_pos=con.execute("SELECT COUNT(*) FROM purchase_orders WHERE status='Ordered'").fetchone()[0])


# ----------------------------------------------------------------- receivables
def receivables(con, sm, as_of):
    f, a = (" AND c.salesman_id = ?", [sm]) if sm else ("", [])
    r = con.execute(
        "SELECT COALESCE(SUM(i.balance_due),0), "
        "COALESCE(SUM(CASE WHEN i.due_date >= ? THEN i.balance_due END),0), "
        "COALESCE(SUM(CASE WHEN julianday(?) - julianday(i.due_date) BETWEEN 1 AND 30 THEN i.balance_due END),0), "
        "COALESCE(SUM(CASE WHEN julianday(?) - julianday(i.due_date) BETWEEN 31 AND 60 THEN i.balance_due END),0), "
        "COALESCE(SUM(CASE WHEN julianday(?) - julianday(i.due_date) > 60 THEN i.balance_due END),0), "
        "COUNT(CASE WHEN i.due_date < ? THEN 1 END) "
        "FROM invoices i JOIN customers c USING(customer_id) WHERE i.balance_due > 0" + f, [as_of] * 5 + a).fetchone()
    top = [dict(customer=x[0], city=x[1], overdue=x[2], oldest_due=x[3]) for x in con.execute(
        "SELECT c.customer_name, c.city, SUM(i.balance_due), MIN(i.due_date) FROM invoices i JOIN customers c USING(customer_id) "
        "WHERE i.balance_due > 0 AND i.due_date < ?" + f + " GROUP BY c.customer_id ORDER BY 3 DESC LIMIT 5", [as_of] + a)]
    return dict(as_of=as_of, outstanding=r[0], not_due=r[1], d1_30=r[2], d31_60=r[3], d60_plus=r[4],
                overdue=r[2] + r[3] + r[4], overdue_invoices=r[5], top_overdue=top)


# ----------------------------------------------------------------- activity
def activity(con, limit=12):
    """Transactions made in the app (app_audit_trail) and live_feed.py events (event_log), newest first.
    If neither exists yet, the latest real records from the dataset are shown instead."""
    items, sources = [], []
    if table_exists(con, "app_audit_trail"):
        rows = con.execute("SELECT event_time, module, action, reference_no, detail, username FROM app_audit_trail ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        if rows:
            sources.append("app")
            items += [dict(time=r[0], module=r[1], type=r[2], ref=r[3], text=f"{r[4]} · by {r[5]}", simulated=False) for r in rows]
    if table_exists(con, "event_log"):
        rows = con.execute("SELECT event_time, module, event_type, reference_no, message FROM event_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        if rows:
            sources.append("event_log")
            items += [dict(time=r[0], module=r[1], type=r[2], ref=r[3], text=r[4], simulated=True) for r in rows]
    if items:
        items.sort(key=lambda e: e["time"] or "", reverse=True)
        return "+".join(sources), items[:limit]
    rows = con.execute(f"""
        SELECT * FROM (
          SELECT o.order_date || ' ' || o.order_time AS t, 'Sales' m, 'ORDER_RECEIVED' ty, o.order_no ref,
                 c.customer_name || ' (' || o.channel || ')' txt FROM sales_orders o JOIN customers c USING(customer_id)
          UNION ALL SELECT i.invoice_date, 'Billing', 'INVOICE', i.invoice_no, c.customer_name || ' - Rs ' || i.invoice_total
                 FROM invoices i JOIN customers c USING(customer_id)
          UNION ALL SELECT b.production_date, 'Production', 'BATCH_COMPLETED', b.batch_no,
                 p.product_name || ': ' || b.actual_output_packets || '/' || b.expected_output_packets || ' packets'
                 FROM production_batches b JOIN products p USING(product_id)
          UNION ALL SELECT r.receipt_date, 'Accounts', 'PAYMENT_RECEIVED', r.receipt_no, c.customer_name || ' paid Rs ' || r.amount
                 FROM customer_payments r JOIN customers c USING(customer_id)
          UNION ALL SELECT p.po_date, 'Purchase', 'PURCHASE_ORDERED', p.po_no, s.supplier_name FROM purchase_orders p JOIN suppliers s USING(supplier_id)
        ) ORDER BY t DESC, ref DESC LIMIT ?""", (limit,)).fetchall()
    return "records", [dict(time=r[0], module=r[1], type=r[2], ref=r[3], text=r[4]) for r in rows]


# ----------------------------------------------------------------- assemble
def build(con, user, start=None, end=None):
    role = user["role"]
    sm = _scope(user)
    start, end, latest, follow = _period(con, start, end)
    out = dict(period=dict(start=start, end=end, latest_data_date=latest, follows_latest=follow),
               scope=dict(territory=user.get("territory")) if sm else None,
               generated_at=datetime.now().isoformat(timespec="seconds"), role=role, sections=[])
    if P.has(role, P.DASH_SALES):
        out["sales"] = sales(con, start, end, sm); out["sections"].append("sales")
    if P.has(role, P.DASH_SALES) or P.has(role, "orders.view"):
        out["recent_orders"] = recent_orders(con, sm)
    if P.has(role, P.DASH_PRODUCTION):
        out["production"] = production(con, start, end); out["sections"].append("production")
    if P.has(role, P.DASH_INVENTORY):
        out["inventory"] = inventory(con); out["sections"].append("inventory")
    if P.has(role, P.DASH_RECEIVABLES):
        out["receivables"] = receivables(con, sm, date.today().isoformat()); out["sections"].append("receivables")
    if P.has(role, P.DASH_ACTIVITY):
        src, items = activity(con)
        out["activity"] = dict(source=src, items=items); out["sections"].append("activity")
        from .market import feed_status
        out["feed"] = feed_status(con)
    out["kpis"] = kpis(out)
    return out


def _inr(x):
    from .formatting import inr
    return inr(x)


def kpis(d):
    """KPI cards for the sections this user may see. Built on the server so the page and the
    live-refresh API always show exactly the same figures."""
    k = []
    if "sales" in d:
        s = d["sales"]
        k += [dict(key="sales_taxable", label="Sales (taxable value)", value=s["taxable"], fmt="inr", icon="graph-up-arrow", tone="good",
                   sub=f"{s['invoices']} invoices · invoice value ₹ {_inr(s['invoice_total'])}"),
              dict(key="orders", label="Orders received", value=s["orders"], fmt="num", icon="cart-check", tone="",
                   sub=f"{s['open_orders']} open now · {s['cancelled']} cancelled in period"),
              dict(key="gst", label="GST collected", value=s["gst"], fmt="inr", icon="receipt-cutoff", tone="",
                   sub=f"CGST ₹ {_inr(s['cgst'])} · SGST ₹ {_inr(s['sgst'])} · IGST ₹ {_inr(s['igst'])}")]
    if "production" in d:
        p = d["production"]
        k += [dict(key="output", label="Packets produced", value=p["output"], fmt="num", icon="gear-wide-connected", tone="good",
                   sub=f"{p['batches']} batches · yield {p['yield_pct']}%"),
              dict(key="wastage", label="Production wastage", value=p["wastage"], fmt="num", icon="trash3", tone="warn",
                   sub=f"{p['wastage_kg']} kg · {p['low_yield']} batches below {int(LOW_YIELD_PCT)}% yield")]
    if "inventory" in d:
        i = d["inventory"]
        n = len(i["rm_alerts"]) + len(i["fg_alerts"])
        k += [dict(key="rm_value", label="Raw material stock value", value=i["rm_value"], fmt="inr", icon="boxes", tone="warn" if n else "good",
                   sub=f"{len(i['rm_alerts'])} materials below reorder · {len(i['fg_alerts'])} products below safety stock")]
    if "receivables" in d:
        r = d["receivables"]
        k += [dict(key="outstanding", label="Customer outstanding", value=r["outstanding"], fmt="inr", icon="hourglass-split",
                   tone="bad" if r["overdue"] else "good", sub=f"Overdue ₹ {_inr(r['overdue'])} on {r['overdue_invoices']} invoices (as of today)")]
    return k


# ---------------------------------------------------------------------------- Phase 10: owner summary (NIT section 3)
def owner_summary(con, today=None):
    """Today's orders, stock levels, variance alerts, cost per packet, outstanding dues - one glance for the owner."""
    from datetime import date as _date, timedelta as _td
    from . import transactions as T, units as U
    t = (today or _date.today()).isoformat()
    orders = con.execute("SELECT COUNT(DISTINCT o.order_no), COALESCE(SUM(i.line_amount),0) FROM sales_orders o JOIN sales_order_items i USING(order_no) "
                         "WHERE o.order_date=? AND o.status NOT IN ('Cancelled','Rejected')", (t,)).fetchone()
    pending = con.execute("SELECT COUNT(*) FROM sales_orders WHERE status='Pending Verification'").fetchone()[0]
    fg, res = T.fg_balances(con), T.fg_reserved(con)
    stock = [dict(product=p["product_name"], packets=fg.get(p["product_id"], 0), text=U.packets_text(fg.get(p["product_id"], 0), p["packets_per_carton"]),
                  reserved=res.get(p["product_id"], 0)) for p in con.execute("SELECT * FROM products ORDER BY product_id")]
    rm_bal = T.rm_balances(con)
    low = [r["rm_name"] for r in con.execute("SELECT rm_id, rm_name, reorder_level FROM raw_materials ORDER BY rm_id") if rm_bal.get(r["rm_id"], 0) < r["reorder_level"]]
    since = ((today or _date.today()) - _td(days=30)).isoformat()
    alerts = []
    for (bno,) in con.execute("SELECT batch_no FROM production_batches WHERE actual_output_packets IS NOT NULL AND production_date >= ? "
                              "ORDER BY production_date DESC, batch_no DESC LIMIT 60", (since,)).fetchall():
        v = T.run_variance(con, bno)
        if v["flags"]:
            alerts.append(dict(batch=bno, product=v["batch"]["product_name"], flags=v["flags"],
                               detail=", ".join(f"{l['rm_name']} {l['pct']:+.1f}%" for l in v["lines"] if l["flag"]) +
                               (f"{', ' if any(l['flag'] for l in v['lines']) else ''}yield {v['yield_']['pct']:+.1f}%" if v["yield_"]["flag"] else "")))
    costs = []
    for p in con.execute("SELECT product_id, product_name FROM products ORDER BY product_id"):
        b = con.execute("SELECT batch_no FROM production_batches WHERE product_id=? AND actual_output_packets IS NOT NULL ORDER BY production_date DESC, batch_no DESC LIMIT 1",
                        (p["product_id"],)).fetchone()
        if b:
            c = T.run_cost(con, b[0])
            costs.append(dict(product=p["product_name"], batch=b[0], per_packet=c["per_packet"], selling=c["selling_rate"], margin=c["margin"],
                              overheads=c["overhead_total"]))
    dues = con.execute("SELECT COALESCE(SUM(balance_due),0), COALESCE(SUM(CASE WHEN due_date < ? THEN balance_due END),0), COUNT(DISTINCT customer_id) "
                       "FROM invoices WHERE balance_due > 0", (t,)).fetchone()
    return dict(today=t, orders=orders[0], order_value=orders[1], pending=pending, stock=stock, low=low, alerts=alerts[:8], alert_count=len(alerts),
                costs=costs, outstanding=dues[0], overdue=dues[1], debtors=dues[2], tolerance=T.setting(con, "variance_tolerance_pct"))
