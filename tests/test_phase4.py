"""Phase 4 verification: business transactions through the web screens.

Covers the plan's order: customers & suppliers -> products & BOM -> sales orders -> purchase orders & goods receipt
-> production (plan, material issue, completion) -> stock ledgers -> GST invoice & dispatch -> payments.
Every test runs on a temporary copy of the original database.
Run from the project folder:   python -m unittest discover -s tests -v
"""
import hashlib, os, re, shutil, sqlite3, sys, tempfile, unittest
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
sys.path.insert(0, PROJECT)
sys.path.insert(0, HERE)

from app import create_app                                   # noqa: E402
from services import permissions as P, transactions as T     # noqa: E402
from test_phase23 import BACKUP_DB, ORIGINAL_SHA256, PASSWORD, USERS, sha256   # noqa: E402

TN_GSTIN = "33ABCDE1234F1Z5"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "t.db")
        shutil.copy(BACKUP_DB, self.db)
        self.app = create_app({"DATABASE": self.db, "TESTING": True})
        self.c = self.app.test_client()
        self.user = None

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def login(self, username):
        with self.c.session_transaction() as s:
            signed_in, tok = "uid" in s, s.get("csrf")
        if signed_in:
            self.c.post("/logout", data={"csrf_token": tok})
        html = self.c.get("/login").get_data(as_text=True)
        tok = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
        r = self.c.post("/login", data={"username": username, "password": PASSWORD, "csrf_token": tok})
        self.assertEqual(r.status_code, 302, username)
        self.user = username

    def post(self, path, data=None, follow=False):
        with self.c.session_transaction() as s:
            tok = s["csrf"]
        return self.c.post(path, data=dict(data or {}, csrf_token=tok), follow_redirects=follow)

    def q(self, sql, *a):
        con = sqlite3.connect(self.db); con.row_factory = sqlite3.Row
        r = con.execute(sql, a).fetchall(); con.close(); return r

    def one(self, sql, *a):
        r = self.q(sql, *a)
        return r[0] if r else None

    def con(self):
        c = sqlite3.connect(self.db); c.row_factory = sqlite3.Row; return c

    def flashes(self, response):
        return response.get_data(as_text=True)

    def ledgers_consistent(self):
        for t, k in (("raw_material_stock_ledger", "rm_id"), ("finished_goods_stock_ledger", "product_id")):
            for row in self.q(f"SELECT {k} AS item, SUM(qty_in)-SUM(qty_out) AS net, MAX(id) AS last FROM {t} GROUP BY {k}"):
                bal = self.one(f"SELECT balance_qty FROM {t} WHERE id=?", row["last"])[0]
                self.assertAlmostEqual(row["net"], bal, places=2, msg=f"{t} {row['item']}")
                self.assertGreaterEqual(bal, -1e-6)

    def no_duplicate_numbers(self):
        for t, k in (("sales_orders", "order_no"), ("invoices", "invoice_no"), ("production_batches", "batch_no"), ("purchase_orders", "po_no"),
                     ("customer_payments", "receipt_no"), ("supplier_payments", "payment_no"), ("dispatches", "dispatch_no"), ("customers", "customer_id")):
            self.assertEqual(self.one(f"SELECT COUNT(*) - COUNT(DISTINCT {k}) FROM {t}")[0], 0, t)

    # ---- helpers that drive the screens
    def products(self):
        return [r[0] for r in self.q("SELECT product_id FROM products ORDER BY product_id")]

    def create_order(self, customer_id, cartons_by_product, channel="Mobile App"):
        pids = self.products()
        r = self.post("/orders/new", {"customer_id": customer_id, "channel": channel, "product_id": pids,
                                      "cartons": [str(cartons_by_product.get(p, 0)) for p in pids]})
        return r.headers.get("Location", "").rsplit("/", 1)[-1] if r.status_code == 302 else None

    def po_form(self, supplier, items, expected=None):
        rms = [r[0] for r in self.q("SELECT rm_id FROM raw_materials ORDER BY rm_id")]
        return {"supplier_id": supplier, "expected_date": expected or (date.today() + timedelta(days=2)).isoformat(), "rm_id": rms,
                "qty": [str(items[m][0]) if m in items else "" for m in rms], "rate": [str(items[m][1]) if m in items else "" for m in rms]}

    def issue_form(self, product_id, overrides=None):
        lines = self.q("SELECT l.rm_id, l.qty_per_batch FROM bom_lines l JOIN bom_header h USING(bom_id) WHERE h.product_id=? AND h.is_active=1", product_id)
        return dict({"action": "issue"}, **{f"qty_{l['rm_id']}": str((overrides or {}).get(l["rm_id"], l["qty_per_batch"])) for l in lines})


# =====================================================================================  1. customers & suppliers
class Masters(Base):
    def test_admin_creates_and_edits_customer(self):
        self.login("admin")
        r = self.post("/customers/new", {"customer_name": "Test Bakery", "customer_type": "Retailer", "gstin": TN_GSTIN.lower(), "phone": "9000000000",
                                         "city": "Coimbatore", "state": "Tamil Nadu", "salesman_id": "S01", "credit_days": "15", "credit_limit": "25000"})
        self.assertEqual(r.status_code, 302)
        c = self.one("SELECT * FROM customers WHERE customer_name='Test Bakery'")
        self.assertEqual((c["customer_id"], c["gstin"], c["state_code"]), ("C041", TN_GSTIN, "33"))
        self.post("/customers/C041/edit", {"customer_name": "Test Bakery", "customer_type": "Retailer", "gstin": TN_GSTIN, "phone": "9111111111",
                                           "city": "Coimbatore", "state": "Tamil Nadu", "salesman_id": "S01", "credit_days": "15", "credit_limit": "30000"})
        self.assertEqual(self.one("SELECT phone, credit_limit FROM customers WHERE customer_id='C041'")[:], ("9111111111", 30000.0))
        trail = self.q("SELECT action, before_json, after_json FROM app_audit_trail WHERE reference_no='C041' ORDER BY id")
        self.assertEqual([t["action"] for t in trail], ["CUSTOMER_CREATED", "CUSTOMER_UPDATED"])
        self.assertIn("9000000000", trail[1]["before_json"]); self.assertIn("9111111111", trail[1]["after_json"])

    def test_customer_validation_rolls_back(self):
        self.login("admin")
        n = self.one("SELECT COUNT(*) FROM customers")[0]
        base = {"customer_name": "X Stores", "customer_type": "Retailer", "city": "Erode", "state": "Tamil Nadu", "salesman_id": "S02"}
        for gst, msg in (("32ABCDE1234F1Z5", "does not match"), ("33ABC", "15 characters"), ("", "GSTIN is required")):
            self.assertIn(msg, self.flashes(self.post("/customers/new", dict(base, gstin=gst), follow=True)))
        name = self.one("SELECT customer_name FROM customers WHERE customer_id='C001'")[0]
        self.assertIn("already exists", self.flashes(self.post("/customers/new", dict(base, customer_name=name, gstin=TN_GSTIN), follow=True)))
        self.assertEqual(self.one("SELECT COUNT(*) FROM customers")[0], n)
        # unregistered retailer: GSTIN cleared
        self.post("/customers/new", dict(base, customer_type="Retailer (Unregistered)", gstin=TN_GSTIN))
        self.assertEqual(self.one("SELECT gstin FROM customers WHERE customer_name='X Stores'")[0], "")

    def test_only_admin_edits_masters(self):
        for u in ("sm.arun", "accounts", "stores", "auditor"):
            self.login(u)
            self.assertEqual(self.post("/customers/new", {"customer_name": "Hack"}).status_code, 403, u)
            self.assertEqual(self.post("/suppliers/new", {"supplier_name": "Hack"}).status_code, 403, u)
            self.assertEqual(self.post("/products/P01", {"selling_rate": 1, "mrp": 2, "safety_stock": 0}).status_code, 403, u)
        self.assertIsNone(self.one("SELECT 1 FROM customers WHERE customer_name='Hack'"))

    def test_supplier_create_edit(self):
        self.login("admin")
        self.post("/suppliers/new", {"supplier_name": "Local Pouch Works", "gstin": "", "city": "Tiruppur", "state": "Tamil Nadu", "supplies": "Pouches", "credit_days": "10"})
        self.assertEqual(self.one("SELECT supplier_id FROM suppliers WHERE supplier_name='Local Pouch Works'")[0], "V08")
        self.post("/suppliers/V08/edit", {"supplier_name": "Local Pouch Works", "gstin": "32AAAAA0000A1Z5", "city": "Tiruppur", "state": "Tamil Nadu", "credit_days": "10"})
        self.assertEqual(self.one("SELECT gstin FROM suppliers WHERE supplier_id='V08'")[0], "")   # wrong state code refused


# =====================================================================================  2. products & BOM
class ProductsBOM(Base):
    def test_material_requirement(self):
        self.login("prod.mgr")
        html = self.c.get("/products/P05?batches=3").get_data(as_text=True)
        self.assertIn("360.0", html)   # potato 120 kg x 3
        con = self.con()
        h, req = T.material_requirement(con, "P05", 3)
        con.close()
        self.assertEqual({r["rm_id"]: r["required"] for r in req}["RM13"], 900)

    def test_price_change_rules(self):
        self.login("admin")
        self.assertIn("cannot exceed the MRP", self.flashes(self.post("/products/P01", {"selling_rate": "59", "mrp": "60", "safety_stock": "600"}, follow=True)))
        self.post("/products/P01", {"selling_rate": "44", "mrp": "60", "safety_stock": "650"})
        p = self.one("SELECT selling_rate, safety_stock FROM products WHERE product_id='P01'")
        self.assertEqual((p[0], p[1]), (44.0, 650))
        self.assertTrue(self.one("SELECT 1 FROM app_audit_trail WHERE action='PRODUCT_UPDATED' AND reference_no='P01'"))
        # existing order lines keep their original rate
        self.assertEqual(self.one("SELECT COUNT(*) FROM sales_order_items WHERE product_id='P01' AND rate<>42")[0], 0)


# =====================================================================================  3. sales orders
class Orders(Base):
    def own_customer(self, sm="S01"):
        return self.one("SELECT customer_id FROM customers WHERE salesman_id=? ORDER BY customer_id LIMIT 1", sm)[0]

    def test_salesman_creates_admin_verifies(self):
        self.login("sm.arun")
        ono = self.create_order(self.own_customer(), {"P05": 20, "P01": 2})
        o = self.one("SELECT * FROM sales_orders WHERE order_no=?", ono)
        self.assertEqual((o["status"], o["salesman_id"], o["order_date"]), ("Pending Verification", "S01", date.today().isoformat()))
        items = {r["product_id"]: r for r in self.q("SELECT * FROM sales_order_items WHERE order_no=?", ono)}
        self.assertEqual((items["P05"]["qty_packets"], items["P05"]["line_amount"], items["P01"]["qty_packets"]), (600, 15000.0, 40))
        self.assertEqual(self.post(f"/orders/{ono}", {"action": "verify"}).status_code, 403)     # salesman cannot verify
        self.login("admin")
        self.post(f"/orders/{ono}", {"action": "verify"})
        o = self.one("SELECT status, verified_by FROM sales_orders WHERE order_no=?", ono)
        self.assertEqual(tuple(o), ("Pending Dispatch", "U01"))

    def test_territory_and_quantity_rules(self):
        self.login("sm.arun")
        n = self.one("SELECT COUNT(*) FROM sales_orders")[0]
        self.assertIsNone(self.create_order(self.own_customer("S04"), {"P01": 1}))
        self.assertIsNone(self.create_order(self.own_customer(), {}))
        self.assertEqual(self.one("SELECT COUNT(*) FROM sales_orders")[0], n)
        other = self.one("SELECT order_no FROM sales_orders WHERE salesman_id='S02' LIMIT 1")[0]
        self.assertEqual(self.c.get(f"/orders/{other}").status_code, 403)
        self.assertEqual(self.c.get(f"/customers/{self.own_customer('S02')}").status_code, 403)

    def test_cancel_rules(self):
        self.login("sm.arun")
        a = self.create_order(self.own_customer(), {"P03": 1})
        b = self.create_order(self.own_customer(), {"P03": 1})
        self.assertIn("Give a reason", self.flashes(self.post(f"/orders/{a}", {"action": "cancel", "reason": ""}, follow=True)))
        self.post(f"/orders/{a}", {"action": "cancel", "reason": "Customer changed mind"})
        self.assertEqual(self.one("SELECT status FROM sales_orders WHERE order_no=?", a)[0], "Cancelled")
        self.login("admin"); self.post(f"/orders/{b}", {"action": "verify"})
        self.login("sm.arun")
        self.assertIn("only their own orders", self.flashes(self.post(f"/orders/{b}", {"action": "cancel", "reason": "late"}, follow=True)))
        self.assertEqual(self.one("SELECT status FROM sales_orders WHERE order_no=?", b)[0], "Pending Dispatch")

    def test_other_roles_cannot_create_orders(self):
        for u in ("prod.mgr", "stores", "accounts", "auditor"):
            self.login(u)
            self.assertEqual(self.post("/orders/new", {"customer_id": "C001"}).status_code, 403, u)


# =====================================================================================  4. purchase orders & GRN
class Purchases(Base):
    def test_po_receive_pay(self):
        self.login("stores")
        before = T.rm_balance(self.con(), "RM07")
        r = self.post("/purchases/new", self.po_form("V05", {"RM07": (500, 45.5)}))
        po = r.headers["Location"].rsplit("/", 1)[-1]
        p = self.one("SELECT * FROM purchase_orders WHERE po_no=?", po)
        self.assertEqual((p["taxable_value"], p["cgst"], p["sgst"], p["total_amount"], p["status"]), (22750.0, 568.75, 568.75, 23888, "Ordered"))
        self.assertEqual(self.one("SELECT COUNT(*) FROM purchase_order_items WHERE po_no=?", po)[0], 1)    # blank rows ignored
        self.assertIn("invoice number from the delivery note", self.flashes(self.post(f"/purchases/{po}", {"action": "receive", "supplier_invoice_no": ""}, follow=True)))
        self.post(f"/purchases/{po}", {"action": "receive", "supplier_invoice_no": "PSDA/7781"})
        self.assertAlmostEqual(T.rm_balance(self.con(), "RM07"), before + 500, places=3)
        led = self.one("SELECT * FROM raw_material_stock_ledger WHERE reference_no=?", po)
        self.assertEqual((led["txn_type"], led["qty_in"], led["rate"]), ("PURCHASE", 500.0, 45.5))
        self.assertIn("Only open purchase orders", self.flashes(self.post(f"/purchases/{po}", {"action": "receive", "supplier_invoice_no": "X1"}, follow=True)))
        self.assertEqual(self.post(f"/purchases/{po}", {"action": "pay", "mode": "NEFT"}).status_code, 403)          # store keeper cannot pay
        self.login("accounts")
        self.post(f"/purchases/{po}", {"action": "pay", "mode": "NEFT", "reference": "UTR123456"})
        self.assertEqual(self.one("SELECT payment_status FROM purchase_orders WHERE po_no=?", po)[0], "Paid")
        self.assertEqual(self.one("SELECT amount FROM supplier_payments WHERE po_no=?", po)[0], 23888)
        self.assertIn("already paid", self.flashes(self.post(f"/purchases/{po}", {"action": "pay", "mode": "NEFT"}, follow=True)))
        self.ledgers_consistent()

    def test_weighted_average_rate(self):
        self.login("stores")
        con = self.con(); bal0, rate0 = T.rm_balance(con, "RM08"), T.rm_avg_rates(con)["RM08"]; con.close()
        po = self.post("/purchases/new", self.po_form("V05", {"RM08": (100, 700)})).headers["Location"].rsplit("/", 1)[-1]
        self.post(f"/purchases/{po}", {"action": "receive", "supplier_invoice_no": "G-1"})
        con = self.con()
        self.assertAlmostEqual(T.rm_avg_rates(con)["RM08"], (bal0 * rate0 + 100 * 700) / (bal0 + 100), places=4)
        con.close()

    def test_po_rules(self):
        self.login("stores")
        n = self.one("SELECT COUNT(*) FROM purchase_orders")[0]
        past = (date.today() - timedelta(days=1)).isoformat()
        self.assertIn("cannot be in the past", self.flashes(self.post("/purchases/new", self.po_form("V05", {"RM07": (10, 40)}, past), follow=True)))
        self.assertIn("at least one material", self.flashes(self.post("/purchases/new", self.po_form("V05", {}), follow=True)))
        self.assertIn("must be more than zero", self.flashes(self.post("/purchases/new", self.po_form("V05", {"RM07": (-5, 40)}), follow=True)))
        self.assertEqual(self.one("SELECT COUNT(*) FROM purchase_orders")[0], n)
        self.login("prod.mgr")
        self.assertEqual(self.post("/purchases/new", self.po_form("V05", {"RM07": (10, 40)})).status_code, 403)


# =====================================================================================  5-6. production & stock ledgers
class Production(Base):
    def plan(self, product="P05", n=1):
        self.login("prod.mgr")
        before = {r[0] for r in self.q("SELECT batch_no FROM production_batches")}
        self.post("/production/plan", {"product_id": product, "batches": str(n), "shift": "Day"})
        return sorted({r[0] for r in self.q("SELECT batch_no FROM production_batches")} - before)

    def test_plan_issue_complete(self):
        out0 = self.one("SELECT SUM(actual_output_packets) FROM production_batches")[0]
        batches = self.plan("P05", 2)
        self.assertEqual(len(batches), 2)
        for b in batches:
            self.assertEqual(self.one("SELECT status FROM production_workflow WHERE batch_no=?", b)[0], "Planned")
            self.assertIsNone(self.one("SELECT actual_output_packets FROM production_batches WHERE batch_no=?", b)[0])
        self.assertEqual(self.one("SELECT SUM(actual_output_packets) FROM production_batches")[0], out0)   # planned batches are not output
        b = batches[0]
        self.assertEqual(self.post(f"/production/{b}", self.issue_form("P05")).status_code, 403)          # production manager cannot issue
        self.login("stores")
        con = self.con(); potato, oil = T.rm_balance(con, "RM05"), T.rm_balance(con, "RM03"); con.close()
        self.post(f"/production/{b}", self.issue_form("P05", {"RM03": 12.6}))
        self.assertEqual(self.one("SELECT status FROM production_workflow WHERE batch_no=?", b)[0], "Materials Issued")
        con = self.con()
        self.assertAlmostEqual(T.rm_balance(con, "RM05"), potato - 120, places=3)
        self.assertAlmostEqual(T.rm_balance(con, "RM03"), oil - 12.6, places=3)
        con.close()
        self.assertAlmostEqual(self.one("SELECT variance_qty FROM production_material_consumption WHERE batch_no=? AND rm_id='RM03'", b)[0], 0.6)
        self.assertEqual(self.post(f"/production/{b}", {"action": "complete", "actual_output": "290"}).status_code, 403)   # store keeper cannot complete
        self.login("prod.mgr")
        fg0 = T.fg_balance(self.con(), "P05")
        self.assertIn("wastage reason", self.flashes(self.post(f"/production/{b}", {"action": "complete", "actual_output": "290"}, follow=True)))
        self.assertIn("cannot be more", self.flashes(self.post(f"/production/{b}", {"action": "complete", "actual_output": "301", "wastage_reason": "x"}, follow=True)))
        self.post(f"/production/{b}", {"action": "complete", "actual_output": "290", "wastage_reason": "Sealing rejects"})
        row = self.one("SELECT * FROM production_batches WHERE batch_no=?", b)
        self.assertEqual((row["actual_output_packets"], row["wastage_packets"], row["yield_pct"], row["wastage_kg"], row["qc_status"]), (290, 10, 96.67, 1.0, "Passed"))
        self.assertAlmostEqual(row["material_cost_per_packet"], round(row["material_cost"] / 290, 2))
        self.assertEqual(T.fg_balance(self.con(), "P05"), fg0 + 290)
        self.assertEqual(self.one("SELECT status FROM production_workflow WHERE batch_no=?", b)[0], "Completed")
        # cancel the other planned batch; an issued/completed batch cannot be cancelled
        self.post(f"/production/{batches[1]}", {"action": "cancel"})
        self.assertEqual(self.one("SELECT status FROM production_workflow WHERE batch_no=?", batches[1])[0], "Cancelled")
        self.assertIn("Only planned batches", self.flashes(self.post(f"/production/{b}", {"action": "cancel"}, follow=True)))
        self.ledgers_consistent()

    def test_issue_rules_roll_back_completely(self):
        b = self.plan("P07")[0]
        self.login("stores")
        ghee = T.rm_balance(self.con(), "RM08")
        led = self.one("SELECT COUNT(*) FROM raw_material_stock_ledger")[0]
        self.assertIn("more than 25% above", self.flashes(self.post(f"/production/{b}", self.issue_form("P07", {"RM08": 20}), follow=True)))
        # make ghee short: issuing more than stock must fail and leave nothing behind
        con = sqlite3.connect(self.db)
        con.execute("INSERT INTO raw_material_stock_ledger (txn_date, rm_id, txn_type, reference_no, qty_in, qty_out, rate, balance_qty) VALUES (?,?,?,?,?,?,?,?)",
                    (date.today().isoformat(), "RM08", "TEST DRAIN", "TEST", 0, ghee - 5, 600, 5)); con.commit(); con.close()
        led += 1
        self.assertIn("Not enough Ghee", self.flashes(self.post(f"/production/{b}", self.issue_form("P07"), follow=True)))
        self.assertEqual(self.one("SELECT COUNT(*) FROM raw_material_stock_ledger")[0], led)          # no partial issues of other materials
        self.assertIsNone(self.one("SELECT 1 FROM production_material_consumption WHERE batch_no=?", b))
        self.assertEqual(self.one("SELECT status FROM production_workflow WHERE batch_no=?", b)[0], "Planned")
        self.assertIn("whole pieces", self.flashes(self.post(f"/production/{b}", self.issue_form("P07", {"RM14": 160.5, "RM08": 5}), follow=True)))

    def test_plan_limits_and_permissions(self):
        self.login("prod.mgr")
        self.assertIn("at most 10", self.flashes(self.post("/production/plan", {"product_id": "P01", "batches": "11", "shift": "Day"}, follow=True)))
        for u in ("stores", "accounts", "sm.arun", "auditor"):
            self.login(u)
            self.assertEqual(self.post("/production/plan", {"product_id": "P01", "batches": "1", "shift": "Day"}).status_code, 403, u)

    def test_production_plan_counts_open_orders_and_wip(self):
        self.login("prod.mgr")
        con = self.con(); before = {p["product_id"]: p for p in T.production_plan(con)}; con.close()
        self.plan("P06", 1)
        con = self.con(); after = {p["product_id"]: p for p in T.production_plan(con)}; con.close()
        self.assertEqual(after["P06"]["in_production"], before["P06"]["in_production"] + 200)

    def test_ledger_page_filters(self):
        self.login("stores")
        html = self.c.get("/inventory/ledger/rm/RM05?type=PURCHASE").get_data(as_text=True)
        self.assertIn("PURCHASE", html); self.assertNotIn("PRODUCTION ISSUE</td>", html)


# =====================================================================================  7-9. invoice, dispatch, payments
class BillingPayments(Base):
    def ready_order(self, customer_sql, cartons):
        """Create + verify an order for a customer and make sure enough finished stock exists (by producing)."""
        self.login("admin")
        cust = self.one(customer_sql)[0]
        ono = self.create_order(cust, cartons)
        self.post(f"/orders/{ono}", {"action": "verify"})
        for pid, n in cartons.items():
            need = n * self.one("SELECT packets_per_carton FROM products WHERE product_id=?", pid)[0]
            while T.fg_balance(self.con(), pid) < need:
                self.login("prod.mgr"); self.post("/production/plan", {"product_id": pid, "batches": "1", "shift": "Day"})
                b = self.one("SELECT batch_no FROM production_workflow WHERE status='Planned' ORDER BY batch_no DESC")[0]
                self.login("stores"); self.post(f"/production/{b}", self.issue_form(pid))
                self.login("prod.mgr"); self.post(f"/production/{b}", {"action": "complete", "actual_output": "100000"})   # rejected (> BOM)
                exp = self.one("SELECT expected_output_packets FROM production_batches WHERE batch_no=?", b)[0]
                self.post(f"/production/{b}", {"action": "complete", "actual_output": str(exp)})
        return ono, cust

    def test_full_cycle_tamil_nadu_retailer(self):
        ono, cust = self.ready_order("SELECT customer_id FROM customers WHERE state='Tamil Nadu' AND customer_type='Retailer' LIMIT 1", {"P05": 20})
        self.login("stores")
        self.assertEqual(self.post(f"/billing/dispatch/{ono}", {"vehicle_no": "TN 37 CK 4521"}).status_code, 403)
        self.login("accounts")
        fg0 = T.fg_balance(self.con(), "P05")
        self.assertIn("vehicle number", self.flashes(self.post(f"/billing/dispatch/{ono}", {"vehicle_no": ""}, follow=True)))
        r = self.post(f"/billing/dispatch/{ono}", {"vehicle_no": "tn 37 ck 4521", "driver_name": "Mani"})
        inv = self.one("SELECT * FROM invoices WHERE order_no=?", ono)
        self.assertTrue(r.headers["Location"].endswith(inv["invoice_no"]))
        self.assertEqual((inv["taxable_value"], inv["cgst"], inv["sgst"], inv["igst"], inv["invoice_total"], inv["balance_due"], inv["payment_status"]),
                         (15000.0, 375.0, 375.0, 0, 15750, 15750, "Unpaid"))
        self.assertTrue(inv["invoice_no"].startswith("INV/"))
        self.assertEqual(inv["due_date"], (date.today() + timedelta(days=self.one("SELECT credit_days FROM customers WHERE customer_id=?", cust)[0])).isoformat())
        self.assertEqual(T.fg_balance(self.con(), "P05"), fg0 - 600)
        d = self.one("SELECT * FROM dispatches WHERE invoice_no=?", inv["invoice_no"])
        self.assertEqual((d["vehicle_no"], d["no_of_cartons"], d["delivery_status"], d["eway_bill_no"]), ("TN 37 CK 4521", 20, "In Transit", ""))
        self.assertEqual(self.one("SELECT status, invoice_no FROM sales_orders WHERE order_no=?", ono)[:], ("Dispatched", inv["invoice_no"]))
        page = self.c.get(f"/billing/invoice/{inv['invoice_no']}").get_data(as_text=True)
        self.assertIn("Fifteen Thousand Seven Hundred Fifty Rupees Only", page)
        self.post(f"/billing/invoice/{inv['invoice_no']}")
        self.assertEqual(self.one("SELECT delivery_status FROM dispatches WHERE invoice_no=?", inv["invoice_no"])[0], "Delivered")
        self.assertIn("Only verified orders", self.flashes(self.post(f"/billing/dispatch/{ono}", {"vehicle_no": "TN 1 A 1"}, follow=True)))
        # payments
        no = inv["invoice_no"]
        self.assertIn("UTR / cheque reference", self.flashes(self.post("/payments/", {"invoice_no": no, "amount": "5000", "mode": "UPI", "reference": ""}, follow=True)))
        self.post("/payments/", {"invoice_no": no, "amount": "5000", "mode": "UPI", "reference": "UTR998877"})
        self.assertEqual(tuple(self.one("SELECT amount_paid, balance_due, payment_status FROM invoices WHERE invoice_no=?", no)), (5000, 10750, "Partially Paid"))
        self.assertIn("more than the balance", self.flashes(self.post("/payments/", {"invoice_no": no, "amount": "10751", "mode": "Cash"}, follow=True)))
        self.post("/payments/", {"invoice_no": no, "amount": "10750", "mode": "Cash"})
        self.assertEqual(tuple(self.one("SELECT amount_paid, balance_due, payment_status FROM invoices WHERE invoice_no=?", no)), (15750, 0, "Paid"))
        self.assertEqual(self.one("SELECT SUM(amount) FROM customer_payments WHERE invoice_no=?", no)[0], 15750)
        for u in ("stores", "sm.arun", "auditor"):
            self.login(u)
            self.assertEqual(self.post("/payments/", {"invoice_no": no, "amount": "1", "mode": "Cash"}).status_code, 403, u)
        self.ledgers_consistent(); self.no_duplicate_numbers()

    def test_interstate_distributor_igst_and_discount(self):
        ono, _ = self.ready_order("SELECT customer_id FROM customers WHERE state='Kerala' AND customer_type='Distributor' LIMIT 1", {"P01": 3})
        self.login("accounts")
        self.post(f"/billing/dispatch/{ono}", {"vehicle_no": "KL 10 AB 1234"})
        inv = self.one("SELECT * FROM invoices WHERE order_no=?", ono)
        taxable = round(60 * 42 * 0.98, 2)
        self.assertEqual((inv["taxable_value"], inv["cgst"], inv["sgst"], inv["igst"], inv["supply_type"]), (taxable, 0, 0, round(taxable * 0.05, 2), "Inter-state (IGST)"))
        self.assertEqual(self.one("SELECT discount_pct FROM invoice_items WHERE invoice_no=?", inv["invoice_no"])[0], 2.0)
        self.assertTrue(self.one("SELECT eway_bill_no FROM dispatches WHERE invoice_no=?", inv["invoice_no"])[0].startswith("REQUIRED"))

    def test_cannot_invoice_without_stock_or_verification(self):
        self.login("admin")
        unverified = self.create_order(self.one("SELECT customer_id FROM customers LIMIT 1")[0], {"P01": 1})
        self.login("accounts")
        self.assertIn("Only verified orders", self.flashes(self.post(f"/billing/dispatch/{unverified}", {"vehicle_no": "TN 1 A 1"}, follow=True)))
        con = self.con(); fg = T.fg_balances(con)
        blocked = next(o[0] for o in con.execute("SELECT order_no FROM sales_orders WHERE status='Pending Dispatch'")
                       if any(fg.get(l["product_id"], 0) < l["qty_packets"] for l in T.order_lines(con, o[0])))
        con.close()
        n = self.one("SELECT COUNT(*) FROM invoices")[0]
        self.assertIn("Not enough finished stock", self.flashes(self.post(f"/billing/dispatch/{blocked}", {"vehicle_no": "TN 1 A 1"}, follow=True)))
        self.assertEqual(self.one("SELECT COUNT(*) FROM invoices")[0], n)

    def test_amount_in_words(self):
        from routes.billing import amount_in_words
        self.assertEqual(amount_in_words(1234567), "Twelve Lakh Thirty Four Thousand Five Hundred Sixty Seven Rupees Only")
        self.assertEqual(amount_in_words(10000000), "One Crore Rupees Only")
        self.assertEqual(amount_in_words(15750), "Fifteen Thousand Seven Hundred Fifty Rupees Only")


# =====================================================================================  cross-cutting
class Integrity(Base):
    def all_get_paths(self):
        po = self.one("SELECT po_no FROM purchase_orders LIMIT 1")[0]
        inv = self.one("SELECT invoice_no FROM invoices LIMIT 1")[0]
        return ["/dashboard", "/api/dashboard", "/customers/", "/customers/C001", "/customers/new", "/customers/C001/edit", "/suppliers/", "/suppliers/new",
                "/suppliers/V01/edit", "/products/", "/products/P01?batches=4", "/orders/", "/orders/?status=all", "/orders/new", "/orders/SO-00500",
                "/purchases/", "/purchases/new", f"/purchases/{po}", "/production/", "/production/?status=all", "/production/PB-00500", "/inventory/",
                "/inventory/ledger/rm/RM01", "/inventory/ledger/fg/P01", "/billing/", f"/billing/invoice/{inv}", "/payments/",
                "/admin/transactions", "/admin/users", "/admin/security-log", "/account/password",
                "/costing/", "/costing/?month=2026-10&product=P05", "/market/", "/market/?rm=RM05", "/live-feed/", "/api/live-feed",
                "/audit/", "/audit/?month=2026-09", "/reports/", "/reports/customer_ageing?asof=2026-10-31", "/reports/rm_stock_variance",
                "/reports/cost_sheet/export.xlsx", "/reports/gst_summary/export.pdf", "/reports/sales_register/export.csv",
                "/audit/pack/2026-10.xlsx", f"/billing/pdf/{inv}", "/inventory/count", "/inventory/count?type=fg",
                "/assistant/", "/assistant/?new=1", "/assistant/log", "/forecast/", "/forecast/?product=P05"] + [f"/m/{m}" for m in P.MODULES]

    def test_get_requests_never_write(self):
        """Browsing every screen as every role changes nothing in any table except the sign-in log."""
        def snapshot():
            con = sqlite3.connect(self.db); out = {}
            for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN ('auth_audit_log','user_credentials','sqlite_sequence')"):
                h = hashlib.sha256()
                for row in con.execute(f"SELECT * FROM {t} ORDER BY rowid"):
                    h.update(repr(tuple(row)).encode())
                out[t] = h.hexdigest()
            con.close(); return out
        before = snapshot()
        for u in USERS:
            self.login(u)
            for path in self.all_get_paths():
                code = self.c.get(path).status_code
                self.assertIn(code, (200, 302, 403), f"{u} {path}")
        self.assertEqual(snapshot(), before)

    def test_every_write_is_audited_with_user(self):
        self.login("sm.arun")
        ono = self.create_order(self.one("SELECT customer_id FROM customers WHERE salesman_id='S01' LIMIT 1")[0], {"P02": 1})
        self.login("admin"); self.post(f"/orders/{ono}", {"action": "verify"})
        rows = self.q("SELECT action, username, role FROM app_audit_trail WHERE reference_no=? ORDER BY id", ono)
        self.assertEqual([(r["action"], r["username"]) for r in rows], [("ORDER_CREATED", "sm.arun"), ("ORDER_VERIFIED", "admin")])
        self.assertEqual(self.c.get("/admin/transactions").status_code, 200)
        self.login("auditor"); self.assertEqual(self.c.get("/admin/transactions").status_code, 200)
        self.login("accounts"); self.assertEqual(self.c.get("/admin/transactions").status_code, 403)

    def test_dashboard_shows_app_transactions(self):
        self.login("admin")
        ono = self.create_order(self.one("SELECT customer_id FROM customers LIMIT 1")[0], {"P01": 1})
        j = self.c.get("/api/dashboard").get_json()
        self.assertIn("app", j["activity"]["source"])
        self.assertEqual(j["recent_orders"][0]["order_no"], ono)
        self.assertEqual(j["period"]["latest_data_date"], date.today().isoformat())

    def test_backup_untouched(self):
        self.assertEqual(sha256(BACKUP_DB), ORIGINAL_SHA256)

    def test_app_and_live_feed_share_the_database(self):
        import live_feed
        self.login("stores")
        po = self.post("/purchases/new", self.po_form("V01", {"RM01": (300, 39)})).headers["Location"].rsplit("/", 1)[-1]
        self.post(f"/purchases/{po}", {"action": "receive", "supplier_invoice_no": "K-55"})
        f = live_feed.Factory(self.db, grn_delay=0, dispatch_delay=0, quiet=True)
        for _ in range(40):
            f.tick()
        # app works after the feed added its columns; new rows get created_at so the feed can read them
        self.login("sm.arun")
        ono = self.create_order(self.one("SELECT customer_id FROM customers WHERE salesman_id='S01' LIMIT 1")[0], {"P01": 1})
        self.assertTrue(self.one("SELECT created_at FROM sales_orders WHERE order_no=?", ono)[0])
        self.login("prod.mgr"); self.post("/production/plan", {"product_id": "P01", "batches": "1", "shift": "Night"})
        b = self.one("SELECT batch_no FROM production_workflow WHERE status='Planned' ORDER BY batch_no DESC")[0]
        self.login("stores"); self.post(f"/production/{b}", self.issue_form("P01"))
        for _ in range(30):
            f.tick()
        self.login("prod.mgr"); self.post(f"/production/{b}", {"action": "complete", "actual_output": "196", "wastage_reason": "Normal breakage"})
        for _ in range(20):
            f.tick()
        f.con.close()
        self.assertEqual(self.one("SELECT status FROM production_workflow WHERE batch_no=?", b)[0], "Completed")
        self.assertEqual(self.one("SELECT status FROM sales_orders WHERE order_no=?", ono)[0], "Pending Verification")   # feed never dispatches unverified orders
        self.ledgers_consistent(); self.no_duplicate_numbers()
        self.login("admin")
        self.assertIn("event_log", self.c.get("/api/dashboard").get_json()["activity"]["source"])


class RouteSweep(Base):
    """Every parameterised Phase 4 route, opened by every role: allowed roles get 200, others 403."""
    def test_detail_routes_by_role(self):
        inv = self.one("SELECT invoice_no FROM invoices LIMIT 1")[0]
        po = self.one("SELECT po_no FROM purchase_orders LIMIT 1")[0]
        s01_order = self.one("SELECT order_no FROM sales_orders WHERE salesman_id='S01' LIMIT 1")[0]
        s01_cust = self.one("SELECT customer_id FROM customers WHERE salesman_id='S01' LIMIT 1")[0]
        checks = [(f"/customers/{s01_cust}", "customers.view"), (f"/customers/{s01_cust}/edit", "customers.edit"), ("/customers/new", "customers.edit"),
                  ("/suppliers/new", "suppliers.edit"), ("/suppliers/V01/edit", "suppliers.edit"), ("/products/P01", "bom.view"),
                  ("/orders/new", "orders.edit"), (f"/orders/{s01_order}", "orders.view"), ("/purchases/new", "purchases.edit"),
                  (f"/purchases/{po}", "purchases.view"), ("/production/PB-00500", "production.view"), ("/inventory/ledger/rm/RM01", "inventory.view"),
                  ("/inventory/ledger/fg/P01", "inventory.view"), (f"/billing/invoice/{inv}", "billing.view")]
        for u, role in USERS.items():
            self.login(u)
            for path, perm in checks:
                self.assertEqual(self.c.get(path).status_code, 200 if P.has(role, perm) else 403, f"{u} {path}")
        self.assertEqual(self.c.get("/inventory/ledger/xx/RM01").status_code, 404)
        self.assertEqual(self.c.get("/orders/SO-99999").status_code, 404)


if __name__ == "__main__":
    unittest.main()
