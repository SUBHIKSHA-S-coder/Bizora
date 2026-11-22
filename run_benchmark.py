"""Run the NIT problem statement section 5 benchmark end to end and check every expected result.

    python run_benchmark.py                 # fresh benchmark.db, all 9 steps through the real web screens, results table
    python run_benchmark.py --keep-db x.db  # keep the database afterwards (then: set OTA_DATABASE=x.db && python app.py)

Each step is done by the role the problem statement names, through the same HTTP routes a person uses
(login, forms, CSRF tokens) - nothing is written to the database directly. Exit code 0 = every check passed.
Writes benchmark_results.md and the month's reports (Excel + PDF) to benchmark_output/.
"""
import argparse
import os
import re
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from seed_benchmark import seed                    # noqa: E402

PASSWORD = os.environ.get("OTA_DEMO_PASSWORD", "Demo@2026")


class Runner:
    def __init__(self, db):
        from app import create_app
        self.db = db
        self.app = create_app({"DATABASE": db, "TESTING": True, "SECRET_KEY": "benchmark-run"})
        self.c = self.app.test_client()
        self.log = []

    # ---------------------------------------------------------------- helpers
    def login(self, user):
        self.c.post("/logout", data={"csrf_token": self._tok()}) if self._tok() else None
        html = self.c.get("/login").get_data(as_text=True)
        tok = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
        r = self.c.post("/login", data={"username": user, "password": PASSWORD, "csrf_token": tok})
        assert r.status_code == 302, f"login failed for {user}"
        self.user = user

    def _tok(self):
        with self.c.session_transaction() as s:
            return s.get("csrf")

    def post(self, path, data, ok_text=None):
        r = self.c.post(path, data=dict(data, csrf_token=self._tok()), follow_redirects=True)
        html = r.get_data(as_text=True)
        err = re.findall(r'alert-danger[^>]*>(.*?)<button', html, re.S)
        if err:
            raise AssertionError(f"{path} refused: {re.sub('<[^>]+>', '', err[0]).strip()}")
        return html

    def q(self, sql, *a):
        con = sqlite3.connect(self.db); con.row_factory = sqlite3.Row
        try:
            return con.execute(sql, a).fetchall()
        finally:
            con.close()

    def step(self, n, who, text):
        self.log.append(f"{n}. [{who}] {text}")
        print(f"  step {n} ({who}): {text}")

    # ---------------------------------------------------------------- the nine steps
    def run(self):
        # 1. purchase of 60 kg flour at 45/kg: purchase order + goods received note
        self.login("supervisor")
        rms = [r[0] for r in self.q("SELECT rm_id FROM raw_materials ORDER BY rm_id")]
        self.post("/purchases/new", {"supplier_id": "V01", "expected_date": "", "rm_id": rms,
                                     "qty": ["60" if m == "RM01" else "" for m in rms], "rate": ["45" if m == "RM01" else "" for m in rms]})
        po = self.q("SELECT po_no FROM purchase_orders ORDER BY po_no DESC LIMIT 1")[0][0]
        self.post(f"/purchases/{po}", {"action": "receive", "supplier_invoice_no": "FS/0001"})
        self.po = po
        self.step(1, "supervisor", f"Purchase {po}: 60 kg flour @ ₹45 received (GRN against supplier invoice FS/0001)")

        # 2. one production run: issue 40 kg flour, 10.5 L oil, 1.2 kg spice mix (packaging is issued from the actual packing)
        self.post("/production/plan", {"product_id": "P01", "batches": "1", "shift": "Day"})
        b = self.q("SELECT batch_no FROM production_batches ORDER BY batch_no DESC LIMIT 1")[0][0]
        self.batch = b
        self.post(f"/production/{b}", {"action": "issue", "qty_RM01": "40", "qty_RM02": "10.5", "qty_RM03": "1.2", "qty_RM04": "", "qty_RM05": "",
                                       "unit_RM01": "kg", "unit_RM02": "litre", "unit_RM03": "kg"})
        self.step(2, "supervisor", f"Run {b}: issued 40 kg flour, 10.5 L oil, 1.2 kg spice mix")

        # 3. actual output 188 good packets, 6 pouches damaged, 9 cartons used
        self.post(f"/production/{b}", {"action": "complete", "actual_output": "188", "wastage_reason": "Breakage while frying and packing",
                                       "damaged_packaging": "6", "cartons_used": "9"})
        self.fg_after_run = self.q("SELECT balance_qty FROM finished_goods_stock_ledger WHERE reference_no=? AND txn_type='PRODUCTION'", b)[0][0]
        self.step(3, "supervisor", "Output 188 good packets, 6 pouches damaged, 9 cartons used")

        # 4. Salesman A on mobile: Retailer A, 150 packets
        self.login("salesman.a")
        self.post("/orders/new", {"customer_id": "C001", "channel": "Mobile App", "product_id": ["P01"], "cartons": ["150"], "unit": ["packets"]})
        self.order_a = self.q("SELECT order_no FROM sales_orders WHERE customer_id='C001' ORDER BY order_no DESC LIMIT 1")[0][0]
        self.step(4, "salesman.a", f"Order {self.order_a}: Retailer A (Tamil Nadu), 150 packets")

        # 5. Admin approves, raises the GST invoice (CGST + SGST) and records dispatch
        self.login("admin")
        self.post(f"/orders/{self.order_a}", {"action": "verify"})
        self.post(f"/billing/dispatch/{self.order_a}", {"vehicle_no": "TN 45 AB 1234", "driver_name": "Driver"})
        self.inv_a = self.q("SELECT invoice_no FROM invoices WHERE order_no=?", self.order_a)[0][0]
        self.fg_after_dispatch = self.q("SELECT balance_qty FROM finished_goods_stock_ledger WHERE reference_no=? AND txn_type='DISPATCH'", self.inv_a)[0][0]
        self.step(5, "admin", f"Approved {self.order_a}, invoice {self.inv_a} (CGST+SGST), dispatched")

        # 6. Salesman B: Distributor B (Karnataka), 120 packets - insufficient stock
        self.login("salesman.b")
        self.post("/orders/new", {"customer_id": "C002", "channel": "Mobile App", "product_id": ["P01"], "cartons": ["120"], "unit": ["packets"]})
        self.order_b = self.q("SELECT order_no FROM sales_orders WHERE customer_id='C002' ORDER BY order_no DESC LIMIT 1")[0][0]
        self.login("admin")
        page = self.c.get(f"/orders/{self.order_b}").get_data(as_text=True)
        m = re.search(r"shortage of <b>(\d+) packets</b>", page)
        self.shortage = int(m.group(1)) if m else None
        self.igst_shown = "IGST (inter-state)" in page
        self.post(f"/orders/{self.order_b}", {"action": "verify"})
        try:
            self.post(f"/billing/dispatch/{self.order_b}", {"vehicle_no": "KA 01 CD 5678"})
            self.dispatch_b_refused = None
        except AssertionError as e:
            self.dispatch_b_refused = str(e)
        self.step(6, "salesman.b + admin", f"Order {self.order_b}: Distributor B (Karnataka) 120 packets - shortage {self.shortage} flagged, "
                                            f"invoice refused: {bool(self.dispatch_b_refused)}")

        # 7. payment of 4,000 from Retailer A
        self.post("/payments/", {"invoice_no": self.inv_a, "amount": "4000", "mode": "UPI", "reference": "UTR-BENCH-0001"})
        self.step(7, "admin", f"Payment ₹4,000 from Retailer A against {self.inv_a}")

        # 8. labour 1,200 and gas/power 600 for the run -> cost per packet
        self.login("supervisor")
        self.post(f"/production/{b}", {"action": "overhead", "category": "Labour", "amount": "1200", "note": "benchmark"})
        self.post(f"/production/{b}", {"action": "overhead", "category": "Power/Gas", "amount": "600", "note": "benchmark"})
        self.step(8, "supervisor", "Labour ₹1,200 and gas/power ₹600 added to the run")

        # 9. the month's reports (section 4.6) as the read-only auditor
        self.login("auditor")
        out = os.path.join(HERE, "benchmark_output")
        os.makedirs(out, exist_ok=True)
        month = self.q("SELECT substr(invoice_date,1,7) FROM invoices LIMIT 1")[0][0]
        from services import reports as R
        start, end = R.month_range(month)
        files = []
        for key in ("sales_register", "sales_by_customer", "sales_by_product", "gst_summary", "gstr1_b2b", "gstr3b", "purchase_register", "stock_summary",
                    "stock_ledger", "production_run_report", "run_cost_sheet", "receipts_register", "customer_ageing"):
            for fmt in ("xlsx", "pdf", "csv"):
                r = self.c.get(f"/reports/{key}/export.{fmt}?start={start}&end={end}&month={month}&asof={end}")
                assert r.status_code == 200, f"{key}.{fmt}: {r.status_code}"
                if fmt != "csv":
                    path = os.path.join(out, f"{key}.{fmt}")
                    with open(path, "wb") as f:
                        f.write(r.data)
                    files.append(path)
        for fmt in ("xlsx", "pdf"):
            r = self.c.get(f"/audit/pack/{month}.{fmt}")
            assert r.status_code == 200
            with open(os.path.join(out, f"audit_pack_{month}.{fmt}"), "wb") as f:
                f.write(r.data)
        r = self.c.get(f"/billing/pdf/{self.inv_a}")
        with open(os.path.join(out, f"invoice_{self.inv_a.replace('/', '-')}.pdf"), "wb") as f:
            f.write(r.data)
        self.month, self.out = month, out
        self.step(9, "auditor", f"{len(files)} report files + audit pack + invoice PDF for {month} written to benchmark_output/")

    # ---------------------------------------------------------------- the results table of section 5
    def checks(self):
        from services import transactions as T
        con = sqlite3.connect(self.db); con.row_factory = sqlite3.Row
        bal = T.rm_balances(con)
        v = T.run_variance(con, self.batch)
        oil = next(l for l in v["lines"] if l["rm_id"] == "RM02")
        inv = con.execute("SELECT * FROM invoices WHERE invoice_no=?", (self.inv_a,)).fetchone()
        out_a = con.execute("SELECT SUM(balance_due) FROM invoices WHERE customer_id='C001'").fetchone()[0]
        tax_b = T.tax_preview(con, self.order_b)
        cost = T.run_cost(con, self.batch)
        con.close()
        rows = [
            ("Flour closing balance", "120 kg", f"{bal['RM01']:g} kg", abs(bal["RM01"] - 120) < 1e-9),
            ("Oil closing balance", "19.5 L", f"{bal['RM02']:g} L", abs(bal["RM02"] - 19.5) < 1e-9),
            ("Pouches closing balance", "306", f"{bal['RM04']:g}", bal["RM04"] == 306),
            ("Finished goods after run", "238 packets", f"{self.fg_after_run} packets", self.fg_after_run == 238),
            ("Finished goods after Retailer A dispatch", "88 packets", f"{self.fg_after_dispatch} packets", self.fg_after_dispatch == 88),
            ("Yield variance", "−6%, flagged", f"{v['yield_']['pct']:+g}%, {'flagged' if v['yield_']['flag'] else 'not flagged'}",
             v["yield_"]["pct"] == -6 and v["yield_"]["flag"]),
            ("Oil consumption variance", "+5%, flagged", f"{oil['pct']:+g}%, {'flagged' if oil['flag'] else 'not flagged'}", oil["pct"] == 5 and oil["flag"]),
            ("Retailer A invoice", "₹7,500 + ₹187.50 + ₹187.50 = ₹7,875",
             f"₹{inv['taxable_value']:,.2f} + ₹{inv['cgst']:,.2f} CGST + ₹{inv['sgst']:,.2f} SGST = ₹{inv['invoice_total']:,}",
             (inv["taxable_value"], inv["cgst"], inv["sgst"], inv["igst"], inv["invoice_total"]) == (7500, 187.5, 187.5, 0, 7875)),
            ("Retailer A outstanding", "₹3,875", f"₹{out_a:,}", out_a == 3875),
            ("Distributor B order", "Shortage of 32 packets flagged; IGST applies",
             f"shortage {self.shortage} flagged; {tax_b['kind']} ₹{tax_b['igst']:,.2f}; invoice refused",
             self.shortage == 32 and self.igst_shown and tax_b["inter"] and tax_b["igst"] == 300 and tax_b["cgst"] == 0 and bool(self.dispatch_b_refused)),
            ("Cost per packet", "your figure, method stated",
             f"₹{cost['per_packet']:.2f} (₹{cost['total']:,.2f} ÷ {cost['good']}); moving weighted average; labour+gas charged to the run",
             cost["per_packet"] == 31.14),
        ]
        return rows, cost

    def report(self, rows, cost):
        ok = all(r[3] for r in rows)
        lines = ["# NIT section 5 benchmark - results", "", f"Run on a fresh database seeded by `seed_benchmark.py`. Steps (by role):", ""]
        lines += [f"- {l}" for l in self.log]
        lines += ["", "| Check | Expected | BIZORA | Result |", "|---|---|---|---|"]
        lines += [f"| {a} | {b} | {c} | {'PASS' if d else 'FAIL'} |" for a, b, c, d in rows]
        lines += ["", "## Cost per packet - how it is calculated", "",
                  "| Item | Quantity | Rate (₹) | Amount (₹) |", "|---|---|---|---|"]
        for l in cost["lines"]:
            lines.append(f"| {l['rm_name']} | {l['actual_qty_issued']:g} | {round(l['rate'], 4):g} | {l['actual_cost']:,.2f} |")
        for k, val in cost["overheads"].items():
            lines.append(f"| {k} (run overhead) | | | {val:,.2f} |")
        lines += [f"| **Total** | | | **{cost['total']:,.2f}** |", "",
                  f"Cost per packet = ₹{cost['total']:,.2f} ÷ {cost['good']} good packets = **₹{cost['per_packet']:.2f}**; "
                  f"margin at ₹{cost['selling_rate']} = ₹{cost['margin']:.2f} ({cost['margin_pct']}%).", "",
                  "Flour is valued at the moving weighted average after the purchase: (100 kg × ₹42 + 60 kg × ₹45) ÷ 160 kg = ₹43.125/kg, "
                  "so 40 kg = ₹1,725.00. (With FIFO the 40 kg would come from the ₹42 opening stock: ₹1,680, and the cost per packet would be ₹30.90.)",
                  "Pouches used = 188 packed + 6 damaged = 194. Cartons used = 9 (180 packets; 8 packets loose).", "",
                  f"**Overall: {'ALL CHECKS PASS' if ok else 'SOME CHECKS FAIL'}**"]
        with open(os.path.join(HERE, "benchmark_results.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--keep-db", help="keep the benchmark database at this path")
    a = ap.parse_args()
    db = a.keep_db or os.path.join(tempfile.mkdtemp(), "benchmark_run.db")
    seed(db, force=True)
    print(f"Seeded section 5 master data into {db}")
    r = Runner(db)
    r.run()
    rows, cost = r.checks()
    ok = r.report(rows, cost)
    w = max(len(x[0]) for x in rows)
    print()
    for name, exp, got, passed in rows:
        print(f"  {'PASS' if passed else 'FAIL'}  {name:<{w}}  expected {exp:<42} got {got}")
    print(f"\n{'ALL 11 CHECKS PASS' if ok else 'SOME CHECKS FAILED'} - details in benchmark_results.md, reports in benchmark_output/")
    if a.keep_db:
        print(f"Database kept: {db}   ->   set OTA_DATABASE={db} && python app.py")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
