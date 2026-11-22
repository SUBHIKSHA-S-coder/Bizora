"""NIT problem statement section 5 - the mandatory benchmark, plus the stock and tax maths behind it.

  Benchmark        all 11 expected results, after running the 9 steps through the real screens by the named roles
  Ledger           every stock balance is derived from its ledger; every movement links to a source document
  DistributorB     the insufficient-stock order: shortage 32 flagged, invoice refused; IGST when it is invoiced later
  Units / Money    unit conversion (kg, g, litre, ml, pcs, packets, cartons) and paise-exact GST arithmetic
  SalesFlow        admin edit / reject before approval, salesman status labels, credit notes instead of deletion,
                   offline order sync (idempotent), WhatsApp share link
  Roles            Production Supervisor and Owner from section 3
  Seed             seed_benchmark.py rebuilds the section 5 master data and never overwrites by accident
"""
import os, re, shutil, sqlite3, sys, tempfile, unittest
from decimal import Decimal

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from run_benchmark import Runner                                # noqa: E402
from seed_benchmark import seed                                 # noqa: E402
from services import money as M, permissions as P, transactions as T, units as U   # noqa: E402

_CACHE = {}


def benchmark_db():
    """Run the benchmark once per test session; each test class gets its own copy of the finished database."""
    if "db" not in _CACHE:
        d = tempfile.mkdtemp()
        db = os.path.join(d, "bench.db")
        seed(db, force=True)
        r = Runner(db)
        r.run()
        _CACHE.update(db=db, runner=r)
    return _CACHE["db"], _CACHE["runner"]


class BenchBase(unittest.TestCase):
    def setUp(self):
        src, self.r = benchmark_db()
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "b.db")
        shutil.copy(src, self.db)
        from app import create_app
        self.app = create_app({"DATABASE": self.db, "TESTING": True, "SECRET_KEY": "t"})
        self.c = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def con(self):
        c = sqlite3.connect(self.db); c.row_factory = sqlite3.Row; return c

    def q(self, sql, *a):
        c = self.con()
        try:
            return c.execute(sql, a).fetchall()
        finally:
            c.close()

    def login(self, user):
        self.c = self.app.test_client()
        html = self.c.get("/login").get_data(as_text=True)
        tok = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
        self.assertEqual(self.c.post("/login", data={"username": user, "password": "Demo@2026", "csrf_token": tok}).status_code, 302, user)

    def tok(self):
        with self.c.session_transaction() as s:
            return s["csrf"]

    def post(self, path, data, follow=True):
        return self.c.post(path, data=dict(data, csrf_token=self.tok()), follow_redirects=follow)


# ====================================================================================== the 11 checks
class Benchmark(BenchBase):
    def test_all_eleven_checks(self):
        rows, cost = self.r.checks()
        self.assertEqual(len(rows), 11)
        for name, exp, got, ok in rows:
            self.assertTrue(ok, f"{name}: expected {exp}, got {got}")

    def test_closing_balances(self):
        con = self.con()
        bal = T.rm_balances(con)
        self.assertEqual((bal["RM01"], bal["RM02"], bal["RM03"], bal["RM04"], bal["RM05"]), (120, 19.5, 3.8, 306, 21))
        self.assertEqual(T.fg_balance(con, "P01"), 88)
        con.close()

    def test_run_variance_and_flags(self):
        con = self.con()
        v = T.run_variance(con, self.r.batch)
        con.close()
        by = {l["rm_id"]: l for l in v["lines"]}
        self.assertEqual((by["RM02"]["pct"], by["RM02"]["flag"]), (5.0, True))           # oil +5%
        self.assertEqual((by["RM01"]["pct"], by["RM01"]["flag"]), (0.0, False))          # flour on standard
        self.assertEqual((by["RM04"]["actual"], by["RM04"]["flag"]), (194, False))       # 188 + 6 damaged; under plan is not waste
        self.assertEqual((by["RM05"]["actual"], by["RM05"]["flag"]), (9, False))
        self.assertEqual((v["yield_"]["pct"], v["yield_"]["flag"]), (-6.0, True))
        self.assertEqual(v["extras"], {"batch_no": self.r.batch, "damaged_packaging": 6, "cartons_used": 9, "loose_packets": 8})
        self.assertEqual(v["tolerance"], 3.0)
        self.assertEqual(sorted(v["flags"]), ["Cooking oil", "Yield"])

    def test_invoice_and_outstanding(self):
        inv = self.q("SELECT * FROM invoices WHERE invoice_no=?", self.r.inv_a)[0]
        self.assertEqual(self.r.inv_a, "INV/" + T.fy(inv["invoice_date"]) + "/00001")      # numbered within the financial year
        self.assertEqual((inv["place_of_supply"], inv["supply_type"]), ("Tamil Nadu", "Intra-state (CGST+SGST)"))
        self.assertEqual((inv["taxable_value"], inv["cgst"], inv["sgst"], inv["igst"], inv["round_off"], inv["invoice_total"]), (7500, 187.5, 187.5, 0, 0, 7875))
        self.assertEqual((inv["amount_paid"], inv["balance_due"], inv["payment_status"]), (4000, 3875, "Partially Paid"))
        item = self.q("SELECT * FROM invoice_items WHERE invoice_no=?", self.r.inv_a)[0]
        self.assertEqual((item["hsn_code"], item["qty_packets"], item["rate"], item["gst_rate"]), ("2106", 150, 50, 5))

    def test_cost_per_packet(self):
        con = self.con()
        c = T.run_cost(con, self.r.batch)
        con.close()
        self.assertEqual((c["ingredients"], c["packaging"], c["overhead_total"], c["total"]), (3435.0, 620.0, 1800.0, 5855.0))
        self.assertEqual((c["per_packet"], c["margin"], c["margin_pct"]), (31.14, 18.86, 37.72))
        flour = next(l for l in c["lines"] if l["rm_id"] == "RM01")
        self.assertEqual((flour["rate"], flour["actual_cost"]), (43.125, 1725.0))          # (100x42 + 60x45) / 160
        from services import costing as Cg
        con = self.con()
        sheet = Cg.cost_sheet(con, self.r.month)
        con.close()
        self.assertEqual(sheet["rows"][0]["cost_per_packet"], 31.14)                       # month cost sheet agrees with the run
        self.assertEqual(sheet["warnings"], [])

    def test_reports_contain_the_benchmark(self):
        self.login("auditor")
        s, e = self.r.month + "-01", self.r.month + "-28"
        html = self.c.get(f"/reports/stock_summary?start={s}&end={e}").get_data(as_text=True)
        self.assertNotIn("MISMATCH", html)
        for key, needles in (("production_run_report", ["FLAGGED", "OUTPUT (good packets)", "Damaged pouches"]),
                             ("gstr1_b2b", ["33AAACR1111A1Z1", "187.50"]), ("gstr3b", ["7,500", "187.50"]), ("sales_by_customer", ["Retailer A", "3,875"]),
                             ("stock_ledger", ["Purchase order / goods received", "Production run (output)", "Tax invoice (dispatch)", "PO-0001"]),
                             ("run_cost_sheet", ["31.14"]), ("customer_ageing", ["Retailer A"]), ("purchase_register", ["PO-0001", "FS/0001"])):
            page = self.c.get(f"/reports/{key}?start={s}&end={e}&asof={e}").get_data(as_text=True)
            for n in needles:
                self.assertIn(n, page, f"{key}: {n}")
            for fmt in ("csv", "xlsx", "pdf"):
                self.assertEqual(self.c.get(f"/reports/{key}/export.{fmt}?start={s}&end={e}").status_code, 200, f"{key}.{fmt}")


# ====================================================================================== ledger & traceability
class Ledger(BenchBase):
    def test_balances_are_derived_from_movements(self):
        for table, col in (("raw_material_stock_ledger", "rm_id"), ("finished_goods_stock_ledger", "product_id")):
            run = {}
            for r in self.q(f"SELECT {col}, qty_in, qty_out, balance_qty FROM {table} ORDER BY id"):
                run[r[0]] = round(run.get(r[0], 0) + r[1] - r[2], 3)
                self.assertAlmostEqual(run[r[0]], r[3], places=3, msg=f"{table} {r[0]}")

    def test_every_movement_has_a_source_document(self):
        docs = {r[0] for r in self.q("SELECT po_no FROM purchase_orders")} | {r[0] for r in self.q("SELECT batch_no FROM production_batches")} \
            | {r[0] for r in self.q("SELECT invoice_no FROM invoices")} | {r[0] for r in self.q("SELECT adjustment_ref FROM stock_adjustments")} \
            | {r[0] for r in self.q("SELECT cn_no FROM credit_notes")}
        for table in ("raw_material_stock_ledger", "finished_goods_stock_ledger"):
            for r in self.q(f"SELECT txn_type, reference_no FROM {table}"):
                if r[0] == "OPENING":
                    self.assertTrue(r[1].startswith("OB-"))
                else:
                    self.assertIn(r[1], docs, f"{table}: {r[0]} {r[1]} has no source document")


# ====================================================================================== Distributor B
class DistributorB(BenchBase):
    def test_shortage_is_flagged_and_dispatch_refused(self):
        self.login("admin")
        page = self.c.get(f"/orders/{self.r.order_b}").get_data(as_text=True)
        self.assertIn("shortage of <b>32 packets</b>", page)
        self.assertIn("IGST (inter-state)", page)
        self.assertIn("Karnataka", page)
        self.assertEqual(self.q("SELECT status FROM sales_orders WHERE order_no=?", self.r.order_b)[0][0], "Pending Dispatch")
        self.assertEqual(self.q("SELECT COUNT(*) FROM invoices WHERE order_no=?", self.r.order_b)[0][0], 0)
        self.assertIn("Not enough finished stock", self.r.dispatch_b_refused)
        plan = {p["product_id"]: p for p in T.production_plan(self.con())}
        self.assertEqual((plan["P01"]["net_requirement"], plan["P01"]["suggested_batches"]), (32, 1))   # "make 1 batch"

    def test_igst_when_stock_arrives(self):
        self.login("supervisor")
        self.post("/production/plan", {"product_id": "P01", "batches": "1", "shift": "Day"})
        b = self.q("SELECT batch_no FROM production_batches ORDER BY batch_no DESC LIMIT 1")[0][0]
        self.post(f"/production/{b}", {"action": "issue", "qty_RM01": "40", "qty_RM02": "10", "qty_RM03": "1200", "unit_RM03": "g",
                                       "qty_RM04": "", "qty_RM05": ""})
        self.post(f"/production/{b}", {"action": "complete", "actual_output": "200", "damaged_packaging": "0", "cartons_used": ""})
        self.login("admin")
        self.post(f"/billing/dispatch/{self.r.order_b}", {"vehicle_no": "KA 01 CD 5678"})
        inv = self.q("SELECT * FROM invoices WHERE order_no=?", self.r.order_b)[0]
        self.assertEqual((inv["place_of_supply"], inv["taxable_value"], inv["cgst"], inv["sgst"], inv["igst"], inv["invoice_total"]),
                         ("Karnataka", 6000, 0, 0, 300, 6300))
        self.assertEqual(T.fg_balance(self.con(), "P01"), 88 + 200 - 120)
        self.assertEqual(self.q("SELECT actual_qty_issued FROM production_material_consumption WHERE batch_no=? AND rm_id='RM03'", b)[0][0], 1.2)   # 1200 g
        self.assertEqual(self.q("SELECT actual_qty_issued FROM production_material_consumption WHERE batch_no=? AND rm_id='RM05'", b)[0][0], 10)    # 200 / 20


# ====================================================================================== units and money
class UnitsAndMoney(unittest.TestCase):
    def test_conversions(self):
        self.assertEqual(U.convert(500, "g", "kg"), Decimal("0.5"))
        self.assertEqual(U.convert(1.2, "kg", "g"), Decimal("1200"))
        self.assertEqual(U.convert(750, "ml", "litre"), Decimal("0.75"))
        self.assertEqual(U.to_stock_unit("10.5", "litre", "litre"), 10.5)
        self.assertEqual(U.to_stock_unit("1500", "g", "kg"), 1.5)
        with self.assertRaises(U.UnitError):
            U.convert(1, "kg", "litre")
        with self.assertRaises(U.UnitError):
            U.to_stock_unit("2.5", "pcs", "pcs")
        self.assertEqual(U.packets(7, "cartons", 20), 140)
        self.assertEqual(U.packets(150, "packets", 20), 150)
        self.assertEqual(U.cartons_and_loose(188, 20), (9, 8))
        self.assertEqual(U.packets_text(238, 20), "238 packets = 11 cartons + 18 loose")
        self.assertEqual(U.packet_weight_kg(12, 200), Decimal("2.4"))

    def test_gst_maths_is_paise_exact(self):
        self.assertEqual(M.gst_split(7500, 5, False), (Decimal("187.50"), Decimal("187.50"), Decimal("0.00")))
        self.assertEqual(M.gst_split(6000, 5, True), (Decimal("0.00"), Decimal("0.00"), Decimal("300.00")))
        self.assertEqual(M.gst_split("0.10", 5, False)[0], Decimal("0.00"))                 # 0.0025 -> 0.00
        self.assertEqual(M.gst_split("0.30", 5, False)[0], Decimal("0.01"))                 # 0.0075 -> 0.01 (half up)
        self.assertEqual(M.line_taxable(3, "0.1"), Decimal("0.30"))                          # float would give 0.30000000000000004
        self.assertEqual(M.round_off(Decimal("7874.50")), (Decimal("7875"), Decimal("0.50")))
        self.assertEqual(M.round_off(Decimal("7874.49")), (Decimal("7874"), Decimal("-0.49")))
        total = sum((M.line_taxable(1, "0.1") for _ in range(10)), Decimal(0))
        self.assertEqual(total, Decimal("1.00"))


# ====================================================================================== sales flow
class SalesFlow(BenchBase):
    def new_order(self, user, customer, qty, unit="packets"):
        self.login(user)
        self.post("/orders/new", {"customer_id": customer, "channel": "Mobile App", "product_id": ["P01"], "cartons": [str(qty)], "unit": [unit]})
        return self.q("SELECT order_no FROM sales_orders ORDER BY order_no DESC LIMIT 1")[0][0]

    def test_admin_edits_then_rejects(self):
        o = self.new_order("salesman.a", "C001", 2, "cartons")
        self.assertEqual(self.q("SELECT qty_packets, line_amount FROM sales_order_items WHERE order_no=?", o)[0][:], (40, 2000))
        self.login("admin")
        item = self.q("SELECT id FROM sales_order_items WHERE order_no=?", o)[0][0]
        self.post(f"/orders/{o}", {"action": "edit", f"qty_{item}": "30", f"rate_{item}": "48"})
        self.assertEqual(self.q("SELECT qty_packets, rate, line_amount FROM sales_order_items WHERE id=?", item)[0][:], (30, 48, 1440))
        t = self.q("SELECT before_json, after_json, username FROM app_audit_trail WHERE action='ORDER_EDITED' AND reference_no=?", o)[0]
        self.assertIn('"packets": 40', t[0]); self.assertIn('"packets": 30', t[1]); self.assertEqual(t[2], "admin")
        self.post(f"/orders/{o}", {"action": "reject", "reason": "Customer asked to hold"})
        self.assertEqual(self.q("SELECT status, remarks FROM sales_orders WHERE order_no=?", o)[0][:], ("Rejected", "Customer asked to hold"))
        self.login("salesman.a")
        page = self.c.get(f"/orders/{o}").get_data(as_text=True)
        self.assertIn("Customer asked to hold", page)
        self.assertEqual(self.post(f"/orders/{o}", {"action": "edit", f"qty_{item}": "1", f"rate_{item}": "1"}, follow=False).status_code, 403)

    def test_salesman_sees_simple_status(self):
        self.login("salesman.a")
        self.assertIn("Invoiced &amp; dispatched", self.c.get(f"/orders/{self.r.order_a}").get_data(as_text=True))
        self.assertEqual(self.c.get(f"/orders/{self.r.order_b}").status_code, 403)          # another salesman's order
        page = self.c.get("/customers/").get_data(as_text=True)                               # customer-wise sales (4.1)
        self.assertIn("Sales this month", page)
        self.assertRegex(page, r"(?s)Retailer A</a>.*?<td class=\"num\">7,500</td><td class=\"num\">7,500</td><td class=\"num\">3,875</td>")
        self.assertNotIn("Distributor B", page)

    def test_posted_invoice_is_cancelled_by_credit_note(self):
        o = self.new_order("salesman.a", "C001", 20)
        self.login("admin")
        self.post(f"/orders/{o}", {"action": "verify"})
        self.post(f"/billing/dispatch/{o}", {"vehicle_no": "TN 45 AB 1234"})
        inv = self.q("SELECT invoice_no FROM invoices WHERE order_no=?", o)[0][0]
        fg = T.fg_balance(self.con(), "P01")
        page = self.post(f"/billing/invoice/{inv}", {"action": "credit_note", "reason": "Wrong product sent", "goods_returned": "1"}).get_data(as_text=True)
        self.assertIn("CN/", page)
        cn = self.q("SELECT * FROM credit_notes WHERE invoice_no=?", inv)[0]
        self.assertEqual((cn["cn_no"][-4:], cn["taxable_value"], cn["total"], cn["goods_returned"]), ("0001", 1000, 1050, 1))
        self.assertEqual(self.q("SELECT COUNT(*) FROM invoices WHERE invoice_no=?", inv)[0][0], 1)               # not deleted
        self.assertEqual(self.q("SELECT balance_due, payment_status FROM invoices WHERE invoice_no=?", inv)[0][:], (0, "Cancelled (credit note)"))
        self.assertEqual(T.fg_balance(self.con(), "P01"), fg + 20)
        self.assertIn("Credit note (goods returned)", self.c.get(f"/reports/stock_ledger?start={self.r.month}-01&end={self.r.month}-28").get_data(as_text=True))
        self.post(f"/billing/invoice/{inv}", {"action": "credit_note", "reason": "again"})
        self.assertEqual(self.q("SELECT COUNT(*) FROM credit_notes WHERE invoice_no=?", inv)[0][0], 1)          # only once
        # an invoice with payments cannot be credited away
        page = self.post(f"/billing/invoice/{self.r.inv_a}", {"action": "credit_note", "reason": "test"}).get_data(as_text=True)
        self.assertIn("settle or refund", page)
        gstr = self.c.get(f"/reports/gstr3b?start={self.r.month}-01&end={self.r.month}-28").get_data(as_text=True)
        self.assertIn("-1,000", gstr)

    def test_offline_orders_sync_once(self):
        self.login("salesman.a")
        body = {"customer_id": "C001", "client_ref": "phone-7f3a-0001", "lines": [{"product_id": "P01", "qty": 7, "unit": "packets"}]}
        r1 = self.c.post("/api/orders", json=body, headers={"X-CSRF-Token": self.tok()})
        r2 = self.c.post("/api/orders", json=body, headers={"X-CSRF-Token": self.tok()})
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.get_json()["order_no"], r2.get_json()["order_no"])
        self.assertEqual(self.q("SELECT COUNT(*) FROM offline_order_refs WHERE client_ref='phone-7f3a-0001'")[0][0], 1)
        self.assertEqual(self.q("SELECT qty_packets FROM sales_order_items WHERE order_no=?", r1.get_json()["order_no"])[0][0], 7)
        note = lambda o: self.q("SELECT detail FROM app_audit_trail WHERE action='ORDER_CREATED' AND reference_no=?", o)[0][0]
        self.assertNotIn("offline", note(r1.get_json()["order_no"]))                                  # sent straight away
        q = dict(body, client_ref="phone-7f3a-0002", queued_at="2026-11-20 10:05")
        o = self.c.post("/api/orders", json=q, headers={"X-CSRF-Token": self.tok()}).get_json()["order_no"]
        self.assertIn("taken offline on the phone at 2026-11-20 10:05", note(o))
        bad = self.c.post("/api/orders", json={"customer_id": "C002", "lines": [{"product_id": "P01", "qty": 1}]}, headers={"X-CSRF-Token": self.tok()})
        self.assertEqual(bad.status_code, 400)
        self.assertIn("another salesman", bad.get_json()["error"])
        self.assertEqual(self.c.post("/api/orders", json=body).status_code, 400)                      # no CSRF token
        anon = self.app.test_client()
        self.assertIn(anon.post("/api/orders", json=body).status_code, (400, 401))
        sw = self.c.get("/sw.js")
        self.assertEqual((sw.status_code, sw.headers.get("Service-Worker-Allowed")), (200, "/"))
        page = self.c.get("/orders/new").get_data(as_text=True)
        for s in ('inputmode="numeric"', "order.js", "packets", "cartons", 'name="viewport"'):
            self.assertIn(s, page)

    def test_whatsapp_share_link(self):
        self.login("admin")
        page = self.c.get(f"/billing/invoice/{self.r.inv_a}").get_data(as_text=True)
        self.assertIn("https://wa.me/919000000101?text=", page)
        token = re.search(r"/billing/share/([A-Za-z0-9_.\-]+)", page.replace("%2F", "/")).group(1)
        anon = self.app.test_client()
        r = anon.get(f"/billing/share/{token}")
        self.assertEqual((r.status_code, r.data[:4]), (200, b"%PDF"))
        self.assertEqual(anon.get(f"/billing/share/{token[:-2]}xx").status_code, 404)


# ====================================================================================== roles
class Roles(BenchBase):
    def test_supervisor_and_owner(self):
        self.assertTrue(all(P.has(P.SUPERVISOR, p) for p in (P.PURCHASE_RECEIVE, P.PRODUCTION_ISSUE, "production.edit", P.RUN_OVERHEAD)))
        self.assertFalse(P.has(P.SUPERVISOR, "billing.edit"))
        self.assertFalse(any(p.endswith(".edit") for p in P.ROLE_PERMISSIONS[P.OWNER]))
        self.login("owner")
        page = self.c.get("/dashboard").get_data(as_text=True)
        for s in ("Owner summary", self.r.batch, "Cooking oil +5.0%", "yield -6.0%", "31.14", "3,875"):
            self.assertIn(s, page)
        self.assertEqual(self.post(f"/orders/{self.r.order_b}", {"action": "verify"}, follow=False).status_code, 403)
        self.assertEqual(self.post("/payments/", {"invoice_no": self.r.inv_a, "amount": "1", "mode": "Cash"}, follow=False).status_code, 403)
        self.login("supervisor")
        self.assertEqual(self.post(f"/billing/dispatch/{self.r.order_b}", {"vehicle_no": "X 1"}, follow=False).status_code, 403)
        self.login("salesman.b")
        self.assertNotIn("Retailer A", self.c.get("/orders/new").get_data(as_text=True))       # only his own customers


# ====================================================================================== seed
class Seed(unittest.TestCase):
    def test_seed_is_section_5_and_safe(self):
        d = tempfile.mkdtemp()
        db = os.path.join(d, "s.db")
        seed(db)
        with self.assertRaises(SystemExit):
            seed(db)                                                   # never overwrites without --force
        con = sqlite3.connect(db)
        self.assertEqual(con.execute("SELECT selling_rate, gst_rate, packets_per_carton FROM products WHERE product_id='P01'").fetchone(), (50, 5, 20))
        self.assertEqual(con.execute("SELECT batch_output_packets FROM bom_header").fetchone()[0], 200)
        self.assertEqual(dict(con.execute("SELECT rm_id, qty_per_batch FROM bom_lines")), {"RM01": 40, "RM02": 10, "RM03": 1.2, "RM04": 200, "RM05": 10})
        self.assertEqual(dict(con.execute("SELECT rm_id, balance_qty FROM raw_material_stock_ledger")), {"RM01": 100, "RM02": 30, "RM03": 5, "RM04": 500, "RM05": 30})
        self.assertEqual(dict(con.execute("SELECT rm_id, rate FROM raw_material_stock_ledger")), {"RM01": 42, "RM02": 140, "RM03": 200, "RM04": 2.5, "RM05": 15})
        self.assertEqual(con.execute("SELECT balance_qty FROM finished_goods_stock_ledger").fetchone()[0], 50)
        self.assertEqual(con.execute("SELECT state FROM company").fetchone()[0], "Tamil Nadu")
        self.assertEqual(dict(con.execute("SELECT customer_name, state FROM customers")), {"Retailer A": "Tamil Nadu", "Distributor B": "Karnataka"})
        self.assertEqual({r[0] for r in con.execute("SELECT role FROM users")},
                         {"Admin", "Salesman", "Production Supervisor", "Auditor (read-only)", "Owner"})
        con.close()
        shutil.rmtree(d, ignore_errors=True)

    def test_original_dataset_untouched(self):
        from test_phase23 import BACKUP_DB, ORIGINAL_SHA256, sha256
        self.assertEqual(sha256(BACKUP_DB), ORIGINAL_SHA256)


if __name__ == "__main__":
    unittest.main()
