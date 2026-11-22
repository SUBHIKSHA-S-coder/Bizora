#!/usr/bin/env python3
"""
LIVE DATA FEED for the Order-to-Audit Management System
-------------------------------------------------------
Continues from the last transaction in order_to_audit.db and keeps writing new
business events with real, current timestamps:

  new sales order -> production batch (BOM issue, wastage) -> invoice + dispatch
  -> customer payment ; reorder -> purchase order -> goods receipt -> supplier payment

Every event keeps the books consistent (stock ledgers, balances, GST, outstanding)
and is also written to the `event_log` table so a dashboard can show a live activity feed.

Usage
  python live_feed.py                       # live, one event every 5 s, runs until Ctrl+C
  python live_feed.py --backfill            # first fill the gap up to yesterday, then go live
  python live_feed.py --interval 2          # faster
  python live_feed.py --max-events 50       # stop after 50 events
  python live_feed.py --db path/to/order_to_audit.db

Only the Python standard library is needed.
"""
import argparse, math, random, sqlite3, sys, time
from datetime import date, datetime, timedelta

try:  # real market reference prices (optional; see live_prices.py)
    from live_prices import latest_rate_for_feed
except ImportError:
    latest_rate_for_feed = None

STATE = "Tamil Nadu"
MAX_BATCHES_PER_DAY = 7
MAX_BATCHES_PER_PRODUCT_DAY = 2

def r2(x): return round(x + 1e-9, 2)
def r3(x): return round(x + 1e-9, 3)
def num(s): return int(str(s).split("-")[-1].split("/")[-1])
def fy(d):  # 'INV/26-27/' style prefix
    y = d.year if d.month >= 4 else d.year - 1
    return f"{y % 100:02d}-{(y + 1) % 100:02d}"


class Factory:
    def __init__(self, db, grn_delay, dispatch_delay, quiet=False):
        self.con = sqlite3.connect(db, timeout=30)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA busy_timeout = 30000")
        self.grn_delay, self.dispatch_delay, self.quiet = grn_delay, dispatch_delay, quiet
        self.shortage_logged = {}
        self.migrate()
        self.load()

    # ------------------------------------------------------------------ setup
    def q(self, sql, *a): return self.con.execute(sql, a).fetchall()
    def q1(self, sql, *a): return self.con.execute(sql, a).fetchone()

    def insert(self, table, row):
        cols = ",".join(row); ph = ",".join("?" * len(row))
        self.con.execute(f"INSERT INTO {table} ({cols}) VALUES ({ph})", list(row.values()))

    def migrate(self):
        """Adds created_at timestamps + event_log table (safe to run repeatedly)."""
        c = self.con
        c.execute("""CREATE TABLE IF NOT EXISTS event_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, event_time TEXT, event_type TEXT,
            module TEXT, reference_no TEXT, amount REAL, message TEXT)""")
        stamp = {"sales_orders": "order_date || ' ' || order_time || ':00'",
                 "invoices": "invoice_date || ' 16:00:00'", "dispatches": "dispatch_date || ' 17:00:00'",
                 "customer_payments": "receipt_date || ' 12:00:00'", "purchase_orders": "po_date || ' 11:00:00'",
                 "supplier_payments": "payment_date || ' 15:00:00'", "production_batches": "production_date || ' 14:00:00'",
                 "raw_material_stock_ledger": "txn_date || ' 10:00:00'", "finished_goods_stock_ledger": "txn_date || ' 10:00:00'"}
        for t, expr in stamp.items():
            cols = [r[1] for r in c.execute(f"PRAGMA table_info({t})")]
            if "created_at" not in cols:
                c.execute(f"ALTER TABLE {t} ADD COLUMN created_at TEXT")
                c.execute(f"UPDATE {t} SET created_at = {expr}")
        cols = [r[1] for r in c.execute("PRAGMA table_info(purchase_order_items)")]
        if "rate_source" not in cols:
            c.execute("ALTER TABLE purchase_order_items ADD COLUMN rate_source TEXT")
            c.execute("UPDATE purchase_order_items SET rate_source = 'SIMULATED' WHERE rate_source IS NULL")
        c.commit()

    def load(self):
        q = self.q
        self.customers = {r["customer_id"]: dict(r) for r in q("SELECT * FROM customers")}
        self.salesmen = {r["salesman_id"]: dict(r) for r in q("SELECT * FROM salesmen")}
        self.suppliers = {r["supplier_id"]: dict(r) for r in q("SELECT * FROM suppliers")}
        self.products = {r["product_id"]: dict(r) for r in q("SELECT * FROM products")}
        self.rm = {r["rm_id"]: dict(r) for r in q("SELECT * FROM raw_materials")}
        self.bom = {}
        for h in q("SELECT * FROM bom_header WHERE is_active=1"):
            lines = [(l["rm_id"], l["qty_per_batch"]) for l in q("SELECT * FROM bom_lines WHERE bom_id=?", h["bom_id"])]
            self.bom[h["product_id"]] = (h["bom_id"], h["batch_output_packets"], lines)

        # stock balances + weighted average cost (replay ledger)
        self.rm_stock = {k: 0.0 for k in self.rm}; self.rm_rate = {k: v["std_rate"] for k, v in self.rm.items()}
        for r in q("SELECT * FROM raw_material_stock_ledger ORDER BY id"):
            k = r["rm_id"]
            if r["qty_in"] > 0:
                before = r["balance_qty"] - r["qty_in"] + r["qty_out"]
                if r["balance_qty"] > 0:
                    self.rm_rate[k] = (max(before, 0) * self.rm_rate[k] + r["qty_in"] * r["rate"]) / r["balance_qty"]
            self.rm_stock[k] = r["balance_qty"]
        self.fg_stock = {k: 0 for k in self.products}
        for r in q("SELECT product_id, balance_qty FROM finished_goods_stock_ledger WHERE id IN "
                   "(SELECT MAX(id) FROM finished_goods_stock_ledger GROUP BY product_id)"):
            self.fg_stock[r["product_id"]] = r["balance_qty"]

        # pending orders
        self.pending = []
        for o in q("SELECT * FROM sales_orders WHERE status='Pending Dispatch' ORDER BY created_at"):
            lines = [(i["product_id"], i["qty_packets"]) for i in q("SELECT * FROM sales_order_items WHERE order_no=?", o["order_no"])]
            created = o["created_at"] or f"{o['order_date']} {o['order_time'] or '00:00'}:00"
            self.pending.append(dict(order_no=o["order_no"], customer_id=o["customer_id"],
                                     created=datetime.fromisoformat(created), lines=lines))
        # open purchase orders
        self.open_po = []
        for p in q("SELECT * FROM purchase_orders WHERE status='Ordered'"):
            self.open_po.append(dict(po_no=p["po_no"], receive_at=datetime.fromisoformat(p["expected_date"] + " 10:00:00")))

        # sequence counters
        def mx(sql):
            v = [num(r[0]) for r in q(sql) if r[0]]
            return max(v) if v else 0
        self.seq = dict(SO=mx("SELECT order_no FROM sales_orders"), PB=mx("SELECT batch_no FROM production_batches"),
                        INV=mx("SELECT invoice_no FROM invoices"), DC=mx("SELECT dispatch_no FROM dispatches"),
                        RCPT=mx("SELECT receipt_no FROM customer_payments"), PO=mx("SELECT po_no FROM purchase_orders"),
                        SP=mx("SELECT payment_no FROM supplier_payments"))
        last = self.q1("SELECT MAX(order_date) d FROM sales_orders")["d"]
        self.last_date = date.fromisoformat(last)

    def refresh(self):
        """Re-read stock, pending orders, open POs and numbering from the database before every event,
        so transactions made in the web app are never overwritten. Keeps live GRN timings."""
        keep = {p["po_no"]: p["receive_at"] for p in getattr(self, "open_po", [])}
        self.load()
        for p in self.open_po:
            if p["po_no"] in keep:
                p["receive_at"] = keep[p["po_no"]]

    def nxt(self, k):
        self.seq[k] += 1; return self.seq[k]

    def log(self, ts, etype, module, ref, amount, msg):
        self.insert("event_log", dict(event_time=ts.strftime("%Y-%m-%d %H:%M:%S"), event_type=etype, module=module,
                                      reference_no=ref, amount=amount, message=msg))
        if not self.quiet:
            print(f"[{ts:%Y-%m-%d %H:%M:%S}] {module:<11} {etype:<18} {ref:<16} {msg}")

    # ------------------------------------------------------------------ events
    def new_order(self, ts):
        c = random.choice(list(self.customers.values()))
        dist = c["customer_type"] == "Distributor"
        weights = {"P01": 22, "P02": 9, "P03": 20, "P04": 8, "P05": 16, "P06": 11, "P07": 7, "P08": 7}
        n = random.randint(2, 5) if dist else random.randint(1, 3)
        prods = []
        while len(prods) < n:
            p = random.choices(list(weights), list(weights.values()))[0]
            if p not in prods: prods.append(p)
        ono = f"SO-{self.nxt('SO'):05d}"
        channel = random.choice(["Mobile App"] * 7 + ["WhatsApp (entered by admin)"] * 2 + ["Phone call (entered by admin)"])
        cancel = random.random() < 0.03
        self.insert("sales_orders", dict(order_no=ono, order_date=ts.date().isoformat(), order_time=ts.strftime("%H:%M"),
            customer_id=c["customer_id"], salesman_id=c["salesman_id"], channel=channel,
            status="Cancelled" if cancel else "Pending Dispatch", verified_by="U01", verified_date=ts.date().isoformat(),
            remarks="Customer cancelled - duplicate order" if cancel else "", invoice_no="",
            created_at=ts.strftime("%Y-%m-%d %H:%M:%S")))
        lines, total = [], 0
        for p in prods:
            pr = self.products[p]
            qty = (random.randint(2, 8) if dist else random.randint(1, 3)) * pr["packets_per_carton"]
            amt = r2(qty * pr["selling_rate"]); total += amt
            self.insert("sales_order_items", dict(order_no=ono, product_id=p, qty_packets=qty, rate=pr["selling_rate"], line_amount=amt))
            lines.append((p, qty))
        sm = self.salesmen[c["salesman_id"]]["name"]
        if cancel:
            self.log(ts, "ORDER_CANCELLED", "Sales", ono, total, f"{c['customer_name']} via {sm} - cancelled")
        else:
            self.pending.append(dict(order_no=ono, customer_id=c["customer_id"], created=ts, lines=lines))
            self.log(ts, "ORDER_RECEIVED", "Sales", ono, r2(total),
                     f"{c['customer_name']} ({c['city']}) via {sm}, {len(lines)} items, Rs {total:,.0f} [{channel}]")
        return True

    def batches_today(self, d, product=None):
        sql = "SELECT COUNT(*) n FROM production_batches WHERE production_date=?"
        return self.q1(sql + (" AND product_id=?" if product else ""), *( [d.isoformat()] + ([product] if product else []) ))["n"]

    def run_production(self, ts, max_batches=1, day_cap=MAX_BATCHES_PER_DAY, product_cap=MAX_BATCHES_PER_PRODUCT_DAY):
        d = ts.date(); done = 0
        demand = {p: 0 for p in self.products}
        for o in self.pending:
            for p, qty in o["lines"]: demand[p] += qty
        need = {p: demand[p] + self.products[p]["safety_stock"] - self.fg_stock[p] for p in self.products}
        for p in sorted(need, key=lambda k: -need[k] / self.bom[k][1]):
            while need[p] > 0 and done < max_batches:
                if self.batches_today(d) >= day_cap or self.batches_today(d, p) >= product_cap:
                    break
                if not self._make_batch(ts, p): break
                need[p] -= self.bom[p][1]; done += 1
            if done >= max_batches: break
        return done > 0

    def _make_batch(self, ts, p):
        bom_id, out, lines = self.bom[p]
        issue = {}
        for r, std in lines:
            m = self.rm[r]
            f = random.uniform(1.0, 1.015) if m["category"] == "Packing Material" else \
                random.uniform(0.99, 1.06) if r == "RM03" else random.uniform(0.995, 1.03)
            issue[r] = (std, math.ceil(std * f) if m["uom"] == "pcs" else r3(std * f))
        short = [r for r, (s, a) in issue.items() if self.rm_stock[r] < a]
        if short:
            last = self.shortage_logged.get(p)
            self.reorder(ts, live=ts.date() == datetime.now().date())
            if last and (ts - last).total_seconds() < 600:
                return False
            self.shortage_logged[p] = ts
            self.log(ts, "MATERIAL_SHORTAGE", "Production", p,
                     0, f"Cannot start {self.products[p]['product_name']} - short of " +
                     ", ".join(self.rm[r]["rm_name"] for r in short))
            return False
        bno = f"PB-{self.nxt('PB'):05d}"; tss = ts.strftime("%Y-%m-%d %H:%M:%S"); d = ts.date().isoformat()
        anomaly = random.random() < 0.04
        yld = random.uniform(0.82, 0.88) if anomaly else random.uniform(0.94, 0.995)
        actual = int(out * yld)
        reason = random.choice(["Oil over-heated, burnt batch", "Power cut during frying", "Dough moisture high - breakage",
                                "Sealing machine fault - pouch leakage"]) if anomaly else \
            random.choice(["Normal breakage"] * 3 + ["Under-weight packets rejected", "Sealing rejects", "Normal frying loss"])
        mcost = 0
        for r, (std, aq) in issue.items():
            rate = self.rm_rate[r]; self.rm_stock[r] = r3(self.rm_stock[r] - aq); mcost += aq * rate
            self.insert("raw_material_stock_ledger", dict(txn_date=d, rm_id=r, txn_type="PRODUCTION ISSUE", reference_no=bno,
                        qty_in=0, qty_out=aq, rate=r2(rate), balance_qty=self.rm_stock[r], created_at=tss))
            self.insert("production_material_consumption", dict(batch_no=bno, production_date=d, product_id=p, rm_id=r,
                        standard_qty=std, actual_qty_issued=aq, variance_qty=r3(aq - std),
                        variance_pct=round((aq - std) / std * 100, 2), rate=r2(rate), actual_cost=r2(aq * rate)))
        self.fg_stock[p] += actual
        self.insert("finished_goods_stock_ledger", dict(txn_date=d, product_id=p, txn_type="PRODUCTION", reference_no=bno,
                    qty_in=actual, qty_out=0, balance_qty=self.fg_stock[p], created_at=tss))
        wt = self.products[p]["net_weight_g"]
        self.insert("production_batches", dict(batch_no=bno, production_date=d, product_id=p, bom_id=bom_id,
            shift="Day" if 6 <= ts.hour < 18 else "Night", supervisor="Murugan K", expected_output_packets=out,
            actual_output_packets=actual, wastage_packets=out - actual, wastage_kg=r3((out - actual) * wt / 1000),
            yield_pct=round(actual / out * 100, 2), wastage_reason=reason, material_cost=r2(mcost),
            material_cost_per_packet=r2(mcost / actual), qc_status="Passed",
            labour_hours=round(random.uniform(14, 20), 1), created_at=tss))
        flag = "  LOW YIELD!" if anomaly else ""
        self.log(ts, "BATCH_COMPLETED", "Production", bno, r2(mcost),
                 f"{self.products[p]['product_name']}: {actual}/{out} packets, yield {actual/out*100:.1f}%, "
                 f"wastage {out-actual} pkts ({reason}){flag}")
        return True

    def dispatch_ready(self, ts, min_age_seconds, limit=1):
        done, still = 0, []
        for o in self.pending:
            ok_age = (ts - o["created"]).total_seconds() >= min_age_seconds
            if done < limit and ok_age and all(self.fg_stock[p] >= qty for p, qty in o["lines"]):
                self._invoice(ts, o); done += 1
            else:
                still.append(o)
        self.pending = still
        return done > 0

    def _invoice(self, ts, o):
        c = self.customers[o["customer_id"]]; d = ts.date(); tss = ts.strftime("%Y-%m-%d %H:%M:%S")
        ino = f"INV/{fy(d)}/{self.nxt('INV'):05d}"; dno = f"DC-{self.nxt('DC'):05d}"
        inter = c["state"] != STATE; sub = cg_t = ig_t = 0; cartons = 0
        for p, qty in o["lines"]:
            pr = self.products[p]; disc = 2.0 if c["customer_type"] == "Distributor" else 0.0
            taxable = r2(qty * pr["selling_rate"] * (1 - disc / 100)); g = pr["gst_rate"]
            cg = 0 if inter else r2(taxable * g / 200); ig = r2(taxable * g / 100) if inter else 0
            self.insert("invoice_items", dict(invoice_no=ino, product_id=p, hsn_code=pr["hsn_code"], qty_packets=qty,
                        rate=pr["selling_rate"], discount_pct=disc, taxable_value=taxable, gst_rate=g, cgst=cg, sgst=cg,
                        igst=ig, line_total=r2(taxable + 2 * cg + ig)))
            sub += taxable; cg_t += cg; ig_t += ig
            cartons += math.ceil(qty / pr["packets_per_carton"])
            self.fg_stock[p] -= qty
            self.insert("finished_goods_stock_ledger", dict(txn_date=d.isoformat(), product_id=p, txn_type="DISPATCH",
                        reference_no=ino, qty_in=0, qty_out=qty, balance_qty=self.fg_stock[p], created_at=tss))
        gross = r2(sub + 2 * cg_t + ig_t); total = round(gross)
        self.insert("invoices", dict(invoice_no=ino, invoice_date=d.isoformat(), order_no=o["order_no"], customer_id=c["customer_id"],
            place_of_supply=c["state"], supply_type="Inter-state (IGST)" if inter else "Intra-state (CGST+SGST)",
            taxable_value=r2(sub), cgst=r2(cg_t), sgst=r2(cg_t), igst=r2(ig_t), round_off=r2(total - gross),
            invoice_total=total, due_date=(d + timedelta(days=c["credit_days"])).isoformat(), generated_by="U01",
            amount_paid=0, balance_due=total, payment_status="Unpaid", created_at=tss))
        self.insert("dispatches", dict(dispatch_no=dno, dispatch_date=d.isoformat(), invoice_no=ino, order_no=o["order_no"],
            vehicle_no=random.choice(["TN 37 CK 4521", "TN 38 BZ 7710", "TN 66 AH 3092"]),
            driver_name=random.choice(["Mani", "Raju", "Kannan"]), no_of_cartons=cartons,
            eway_bill_no=str(random.randint(10**11, 10**12 - 1)) if total > 50000 or inter else "",
            delivery_status="In Transit", created_at=tss))
        self.con.execute("UPDATE sales_orders SET status='Dispatched', invoice_no=? WHERE order_no=?", (ino, o["order_no"]))
        gst = 2 * cg_t + ig_t
        self.log(ts, "INVOICE_DISPATCHED", "Billing", ino, total,
                 f"{o['order_no']} -> {c['customer_name']}: Rs {total:,} (GST Rs {gst:,.2f}), {cartons} cartons, {dno}")

    def collect_payment(self, ts, by_due_date=False):
        rows = self.q("SELECT i.invoice_no, i.customer_id, i.invoice_total, i.amount_paid, i.balance_due, i.due_date, "
                      "c.payment_behaviour, c.customer_name, c.salesman_id FROM invoices i JOIN customers c USING(customer_id) "
                      "WHERE i.balance_due > 0")
        d = ts.date(); paid_any = False
        p_today = {"Prompt": 0.6, "Average": 0.25, "Slow": 0.06, "Defaulter": 0.01}
        w_live = {"Prompt": 6, "Average": 3, "Slow": 1, "Defaulter": 0.1}
        if by_due_date:
            cands = [r for r in rows if date.fromisoformat(r["due_date"]) <= d and random.random() < p_today[r["payment_behaviour"]]]
        else:
            if not rows: return False
            r = random.choices(rows, [w_live[x["payment_behaviour"]] for x in rows])[0]; cands = [r]
        for r in cands:
            amt = r["balance_due"] if random.random() > 0.15 or r["amount_paid"] > 0 else round(r["invoice_total"] * 0.5)
            paid = r["amount_paid"] + amt; bal = r["invoice_total"] - paid
            rno = f"RCPT-{self.nxt('RCPT'):05d}"
            mode = random.choice(["UPI", "UPI", "NEFT", "Cheque", "Cash"]) if amt < 200000 else "NEFT"
            self.insert("customer_payments", dict(receipt_no=rno, receipt_date=d.isoformat(), customer_id=r["customer_id"],
                        invoice_no=r["invoice_no"], amount=amt, mode=mode, reference=f"UTR{random.randint(10**9, 10**10-1)}",
                        collected_by=r["salesman_id"], recorded_by="U04", created_at=ts.strftime("%Y-%m-%d %H:%M:%S")))
            self.con.execute("UPDATE invoices SET amount_paid=?, balance_due=?, payment_status=? WHERE invoice_no=?",
                             (paid, bal, "Paid" if bal <= 0 else "Partially Paid", r["invoice_no"]))
            self.log(ts, "PAYMENT_RECEIVED", "Accounts", rno, amt,
                     f"{r['customer_name']} paid Rs {amt:,} by {mode} against {r['invoice_no']} (balance Rs {bal:,})")
            paid_any = True
        return paid_any

    def reorder(self, ts, live):
        on_order = {}
        for po in self.open_po:
            for it in self.q("SELECT rm_id, ordered_qty FROM purchase_order_items WHERE po_no=?", po["po_no"]):
                on_order[it["rm_id"]] = on_order.get(it["rm_id"], 0) + it["ordered_qty"]
        by_sup = {}
        for k, m in self.rm.items():
            if self.rm_stock[k] + on_order.get(k, 0) < m["reorder_level"] * 1.6:
                by_sup.setdefault(m["default_supplier_id"], []).append(k)
        d = ts.date()
        for v, items in by_sup.items():
            sup = self.suppliers[v]; po_no = f"PO-{self.nxt('PO'):04d}"
            lead = max(self.rm[k]["lead_time_days"] for k in items)
            exp = d + timedelta(days=lead)
            tot = tax = 0
            for k in items:
                m = self.rm[k]; qty = m["reorder_qty"]
                real_rate, basis = latest_rate_for_feed(self.con, k, ts.date()) if latest_rate_for_feed else (None, None)
                if real_rate:   # real actual-invoice or Agmarknet reference rate, used as-is
                    rate, rate_source = r2(real_rate), basis
                else:           # no real price available -> simulated, and labelled as such
                    rate, rate_source = r2(m["std_rate"] * random.uniform(1.0, 1.07)), "SIMULATED"
                taxable = r2(qty * rate); gt = r2(taxable * m["gst_rate"] / 100)
                self.insert("purchase_order_items", dict(po_no=po_no, rm_id=k, ordered_qty=qty, received_qty=0, received_date=None,
                            uom=m["uom"], rate=rate, taxable_value=taxable, gst_rate=m["gst_rate"], cgst=r2(gt / 2), sgst=r2(gt / 2),
                            line_total=r2(taxable + gt), rate_source=rate_source))
                tot += taxable; tax += gt
            self.insert("purchase_orders", dict(po_no=po_no, po_date=d.isoformat(), supplier_id=v,
                        supplier_invoice_no=f"{v}/{random.randint(1000, 9999)}", expected_date=exp.isoformat(), grn_date=None,
                        status="Ordered", taxable_value=r2(tot), cgst=r2(tax / 2), sgst=r2(tax / 2), total_amount=round(tot + tax),
                        itc_eligible="Yes" if sup["gstin"] else "No (unregistered supplier)",
                        due_date=(exp + timedelta(days=sup["credit_days"])).isoformat(), payment_status="Unpaid",
                        created_at=ts.strftime("%Y-%m-%d %H:%M:%S")))
            receive_at = ts + timedelta(seconds=self.grn_delay) if live else datetime.combine(exp, datetime.min.time()).replace(hour=10)
            self.open_po.append(dict(po_no=po_no, receive_at=receive_at))
            self.log(ts, "PURCHASE_ORDERED", "Purchase", po_no, round(tot + tax),
                     f"{sup['supplier_name']}: " + ", ".join(self.rm[k]["rm_name"] for k in items) + " (stock below reorder level)")
        return bool(by_sup)

    def receive_due(self, ts):
        due = [p for p in self.open_po if p["receive_at"] <= ts]
        for po in due:
            self.open_po.remove(po); tss = ts.strftime("%Y-%m-%d %H:%M:%S"); d = ts.date().isoformat()
            for it in self.q("SELECT * FROM purchase_order_items WHERE po_no=?", po["po_no"]):
                k, qty, rate = it["rm_id"], it["ordered_qty"], it["rate"]
                old = self.rm_stock[k]; self.rm_stock[k] = r3(old + qty)
                self.rm_rate[k] = (max(old, 0) * self.rm_rate[k] + qty * rate) / self.rm_stock[k]
                self.insert("raw_material_stock_ledger", dict(txn_date=d, rm_id=k, txn_type="PURCHASE", reference_no=po["po_no"],
                            qty_in=qty, qty_out=0, rate=rate, balance_qty=self.rm_stock[k], created_at=tss))
                self.con.execute("UPDATE purchase_order_items SET received_qty=?, received_date=? WHERE po_no=? AND rm_id=?",
                                 (qty, d, po["po_no"], k))
            self.con.execute("UPDATE purchase_orders SET status='Received', grn_date=? WHERE po_no=?", (d, po["po_no"]))
            self.log(ts, "GOODS_RECEIVED", "Stores", po["po_no"], 0, "GRN posted, raw material stock updated")
        return bool(due)

    def pay_suppliers(self, ts, live):
        d = ts.date().isoformat()
        sql = "SELECT * FROM purchase_orders WHERE status='Received' AND payment_status='Unpaid'" + ("" if live else " AND due_date<=?")
        rows = self.q(sql) if live else self.q(sql, d)
        if live: rows = rows[:1]
        for po in rows:
            spn = f"SP-{self.nxt('SP'):04d}"
            self.insert("supplier_payments", dict(payment_no=spn, payment_date=d, supplier_id=po["supplier_id"], po_no=po["po_no"],
                        amount=po["total_amount"], mode="Cash" if po["supplier_id"] == "V04" else "NEFT", recorded_by="U04",
                        created_at=ts.strftime("%Y-%m-%d %H:%M:%S")))
            self.con.execute("UPDATE purchase_orders SET payment_status='Paid' WHERE po_no=?", (po["po_no"],))
            self.log(ts, "SUPPLIER_PAID", "Accounts", spn, po["total_amount"],
                     f"Paid {self.suppliers[po['supplier_id']]['supplier_name']} Rs {po['total_amount']:,} for {po['po_no']}")
        return bool(rows)

    def deliver_in_transit(self, ts):
        self.con.execute("UPDATE dispatches SET delivery_status='Delivered' WHERE delivery_status='In Transit' AND created_at <= ?",
                         ((ts - timedelta(seconds=max(self.dispatch_delay * 2, 120))).strftime("%Y-%m-%d %H:%M:%S"),))

    # ------------------------------------------------------------------ drivers
    def backfill(self, until):
        """Simulate whole business days from the day after the last order up to `until` (inclusive)."""
        d = self.last_date + timedelta(days=1)
        if d > until:
            print("Nothing to backfill - data is already up to date."); return
        print(f"Backfilling {d} -> {until} ...")
        q0 = self.quiet; self.quiet = True
        while d <= until:
            self.con.execute("BEGIN IMMEDIATE")
            self.refresh()
            at = lambda h, m=0: datetime.combine(d, datetime.min.time()).replace(hour=h, minute=m)
            self.receive_due(at(9))
            if d.weekday() != 6:
                for _ in range(max(1, int(random.gauss(6, 1.6)))):
                    self.new_order(at(random.randint(9, 18), random.randint(0, 59)))
                self.run_production(at(13), max_batches=MAX_BATCHES_PER_DAY)
                self.dispatch_ready(at(16), min_age_seconds=86400, limit=999)
                self.reorder(at(17), live=False)
            self.collect_payment(at(12), by_due_date=True)
            self.pay_suppliers(at(15), live=False)
            self.deliver_in_transit(at(23, 59))
            self.con.commit(); d += timedelta(days=1)
        self.quiet = q0
        print(f"Backfill done. Orders now up to SO-{self.seq['SO']:05d}, invoices up to {self.seq['INV']:05d}.")

    def tick(self):
        self.con.execute("BEGIN IMMEDIATE")   # lock: the web app waits while this event is written
        try:
            self._tick()
        except Exception:
            self.con.rollback()
            raise

    def _tick(self):
        self.refresh()
        ts = datetime.now().replace(microsecond=0)
        self.receive_due(ts); self.deliver_in_transit(ts)
        actions = [(self.new_order, 34), (lambda t: self.dispatch_ready(t, self.dispatch_delay, limit=2), 24),
                   (lambda t: self.run_production(t, 2, day_cap=10**6, product_cap=10**6), 24), (lambda t: self.collect_payment(t), 12),
                   (lambda t: self.reorder(t, live=True), 4), (lambda t: self.pay_suppliers(t, live=True), 2)]
        order = random.choices(actions, [w for _, w in actions], k=6)
        for fn, _ in order:  # try weighted picks until one actually produces an event
            if fn(ts): break
        else:
            self.new_order(ts)
        self.con.commit()


def main():
    ap = argparse.ArgumentParser(description="Live data feed for the Order-to-Audit dataset")
    ap.add_argument("--db", default="order_to_audit.db")
    ap.add_argument("--interval", type=float, default=5, help="seconds between events (default 5)")
    ap.add_argument("--max-events", type=int, default=0, help="stop after N events (0 = run forever)")
    ap.add_argument("--backfill", action="store_true", help="first simulate the days between the last record and yesterday")
    ap.add_argument("--grn-delay", type=int, default=120, help="live mode: seconds until a purchase order is received")
    ap.add_argument("--dispatch-delay", type=int, default=60, help="live mode: minimum seconds between order and dispatch")
    ap.add_argument("--seed", type=int, default=None)
    a = ap.parse_args()
    if a.seed is not None: random.seed(a.seed)
    f = Factory(a.db, a.grn_delay, a.dispatch_delay)
    if a.backfill:
        f.backfill(date.today() - timedelta(days=1))
    now = datetime.now()
    for po in f.open_po:  # live mode runs on compressed time: deliver outstanding POs soon
        po["receive_at"] = min(po["receive_at"], now + timedelta(seconds=a.grn_delay))
    print(f"Live feed started on {a.db} - one event every {a.interval}s. Press Ctrl+C to stop.\n")
    n = 0
    try:
        while True:
            f.tick(); n += 1
            if a.max_events and n >= a.max_events: break
            time.sleep(a.interval)
    except KeyboardInterrupt:
        pass
    f.con.commit(); f.con.close()
    print(f"\nStopped after {n} live events.")


if __name__ == "__main__":
    main()
