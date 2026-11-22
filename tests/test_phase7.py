"""Phase 7 - final end-to-end testing.

These tests drive the web screens exactly as the demonstration does, one role at a time:

  DemoScenario        the 11-step order-to-audit cycle (20 cartons of Potato Chips) from order to auditor review
  ShortageAndAdjust   a physical count reveals a raw-material shortage -> approved adjustment -> production is
                      blocked -> purchase order + GRN -> production goes ahead
  PartialPayments     several part-payments, over-payment refused, ageing and overdue reports follow the balance
  AllRoles            one sign-in per role: what each can open, and that each is refused the others' actions
  AfterTheCycle       reports and exports after the whole cycle still balance; original backup untouched

Market price fetching from the internet is NOT tested here (these tests must run offline).
It has its own suite:  python -m unittest discover -s tests_online -v
"""
import os, sys, unittest
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from services import permissions as P, reports as R, transactions as T   # noqa: E402
from test_phase23 import BACKUP_DB, ORIGINAL_SHA256, USERS, sha256      # noqa: E402
from test_phase4 import Base                                            # noqa: E402

CUSTOMER = "C008"            # Bharath Super Market, Coimbatore - TN retailer in sm.arun's territory, nothing unpaid (credit check passes)
PRODUCT = "P05"              # Potato Chips 100 g: 30 packets per carton, Rs 25, 5% GST, BOM batch = 300 packets


class Scenario(Base):
    """Helpers that click through the screens."""

    def page(self, path):
        r = self.c.get(path)
        self.assertEqual(r.status_code, 200, path)
        return r.get_data(as_text=True)

    def plan_batches(self, product, n):
        self.login("prod.mgr")
        before = {r[0] for r in self.q("SELECT batch_no FROM production_batches")}
        self.post("/production/plan", {"product_id": product, "batches": str(n), "shift": "Day"})
        return sorted({r[0] for r in self.q("SELECT batch_no FROM production_batches")} - before)

    def rm(self, rm_id):
        return T.rm_balance(self.con(), rm_id)

    def fg(self, pid):
        return T.fg_balance(self.con(), pid)

    def trail(self, ref):
        return [(r["action"], r["username"]) for r in self.q("SELECT action, username FROM app_audit_trail WHERE reference_no=? ORDER BY id", ref)]


class DemoScenario(Scenario):
    def test_complete_order_to_audit_cycle(self):
        # 1. Salesman creates an order for 20 cartons of Potato Chips
        self.login("sm.arun")
        ono = self.create_order(CUSTOMER, {PRODUCT: 20})
        self.assertIsNotNone(ono)
        o = self.one("SELECT * FROM sales_orders WHERE order_no=?", ono)
        self.assertEqual((o["status"], o["customer_id"], o["salesman_id"]), ("Pending Verification", CUSTOMER, "S01"))
        line = self.one("SELECT * FROM sales_order_items WHERE order_no=?", ono)
        self.assertEqual((line["product_id"], line["qty_packets"], line["line_amount"]), (PRODUCT, 600, 15000))
        self.assertEqual(self.post(f"/orders/{ono}", {"action": "verify"}).status_code, 403)     # a salesman cannot approve

        # 2. Admin verifies and approves it
        self.login("admin")
        self.assertIn("Credit", self.page(f"/orders/{ono}"))
        self.assertTrue(T.order_check(self.con(), ono)["credit_ok"])
        self.post(f"/orders/{ono}", {"action": "verify"})
        self.assertEqual(self.one("SELECT status, verified_by FROM sales_orders WHERE order_no=?", ono)[:], ("Pending Dispatch", "U01"))          # admin is user U01

        # 3. Production manager creates batches (stock 179 < 600, so production is needed)
        fg0 = self.fg(PRODUCT)
        self.assertLess(fg0, 600)
        self.login("accounts")
        self.assertIn("Not enough finished stock", self.post(f"/billing/dispatch/{ono}", {"vehicle_no": "TN 37 CK 4521"}, follow=True).get_data(as_text=True))
        batches = self.plan_batches(PRODUCT, 2)
        self.assertEqual(len(batches), 2)

        # 4. System calculates BOM material requirements
        req = {r["rm_id"]: r for r in T.material_requirement(self.con(), PRODUCT, 2)[1]}
        self.assertEqual(req["RM05"]["required"], 240)           # potato 120 kg per batch
        self.assertEqual(req["RM03"]["required"], 24)            # oil 12 L per batch
        self.assertIn("Potato", self.page(f"/production/{batches[0]}"))

        # 5. Store keeper issues raw materials (batch 1 uses 12.6 L oil against the BOM's 12 L)
        self.login("stores")
        potato0, oil0 = self.rm("RM05"), self.rm("RM03")
        self.post(f"/production/{batches[0]}", self.issue_form(PRODUCT, {"RM03": 12.6}))
        self.post(f"/production/{batches[1]}", self.issue_form(PRODUCT))
        self.assertAlmostEqual(self.rm("RM05"), potato0 - 240, places=3)
        self.assertAlmostEqual(self.rm("RM03"), oil0 - 24.6, places=3)

        # 6. Production records actual output and wastage
        self.login("prod.mgr")
        self.post(f"/production/{batches[0]}", {"action": "complete", "actual_output": "290", "wastage_reason": "Sealing rejects"})
        self.post(f"/production/{batches[1]}", {"action": "complete", "actual_output": "300"})
        b1 = self.one("SELECT * FROM production_batches WHERE batch_no=?", batches[0])
        self.assertEqual((b1["actual_output_packets"], b1["wastage_packets"], b1["yield_pct"]), (290, 10, 96.67))

        # 7. Finished-goods stock updates
        self.assertEqual(self.fg(PRODUCT), fg0 + 590)

        # 8. Accountant generates the GST invoice   9. Dispatch is recorded
        self.login("accounts")
        self.post(f"/billing/dispatch/{ono}", {"vehicle_no": "TN 37 CK 4521", "driver_name": "Mani"})
        inv = self.one("SELECT * FROM invoices WHERE order_no=?", ono)
        self.assertEqual((inv["taxable_value"], inv["cgst"], inv["sgst"], inv["igst"], inv["invoice_total"]), (15000, 375, 375, 0, 15750))
        self.assertEqual(self.fg(PRODUCT), fg0 + 590 - 600)
        d = self.one("SELECT * FROM dispatches WHERE invoice_no=?", inv["invoice_no"])
        self.assertEqual((d["vehicle_no"], d["no_of_cartons"], d["delivery_status"]), ("TN 37 CK 4521", 20, "In Transit"))
        pdf = self.c.get(f"/billing/pdf/{inv['invoice_no']}")
        self.assertTrue(pdf.data.startswith(b"%PDF"))
        self.post(f"/billing/invoice/{inv['invoice_no']}")                                     # delivery confirmed
        self.assertEqual(self.one("SELECT delivery_status FROM dispatches WHERE invoice_no=?", inv["invoice_no"])[0], "Delivered")

        # 10. Customer payment is received (part, then the balance)
        no = inv["invoice_no"]
        self.post("/payments/", {"invoice_no": no, "amount": "10000", "mode": "UPI", "reference": "UTR4401"})
        self.assertEqual(self.one("SELECT payment_status FROM invoices WHERE invoice_no=?", no)[0], "Partially Paid")
        self.post("/payments/", {"invoice_no": no, "amount": "5750", "mode": "NEFT", "reference": "UTR4402"})
        self.assertEqual(tuple(self.one("SELECT amount_paid, balance_due, payment_status FROM invoices WHERE invoice_no=?", no)), (15750, 0, "Paid"))

        # 11. Auditor checks stock and material variances
        self.login("auditor")
        month = date.today().isoformat()[:7]
        audit = self.page(f"/audit/?month={month}")
        self.assertIn("BOM standard vs actual", audit)
        con = self.con()
        start, end = R.month_range(month)
        p = dict(start=start, end=end, month=month, asof=end)
        bom = R.run(con, "bom_variance", p)
        oil = next(r for r in bom["rows"] if r[0] == "RM03")
        self.assertAlmostEqual(oil[bom["cols"].index("Variance qty")], 0.6, places=3)
        yields = {r[0]: r for r in R.run(con, "production_yield", p)["rows"]}
        self.assertIn(batches[0], yields)
        self.assertEqual(R.run(con, "sales_register", p)["rows"][-1][0], no)
        con.close()
        self.assertEqual(self.post("/audit/adjustments/49").status_code, 403)                  # the auditor changes nothing
        self.assertEqual(self.page("/reports/bom_variance_batches?start=%s&end=%s" % (start, end)).count(batches[0]), 1)

        # the trail shows who did every step
        self.assertEqual(self.trail(ono), [("ORDER_CREATED", "sm.arun"), ("ORDER_VERIFIED", "admin")])
        self.assertEqual([a for a, _ in self.trail(batches[0])], ["BATCH_PLANNED", "MATERIALS_ISSUED", "BATCH_COMPLETED"])
        self.assertEqual([u for _, u in self.trail(batches[0])], ["prod.mgr", "stores", "prod.mgr"])
        actions = [a for a, _ in self.trail(no)]
        self.assertEqual(actions[0], "INVOICED_AND_DISPATCHED")
        self.assertIn("DELIVERED", actions)
        pays = self.q("SELECT username FROM app_audit_trail WHERE action='PAYMENT_RECEIVED' AND detail LIKE ?", f"%{no}%")
        self.assertEqual([r[0] for r in pays], ["accounts", "accounts"])
        self.ledgers_consistent(); self.no_duplicate_numbers()


class ShortageAndAdjust(Scenario):
    def test_count_shortage_blocks_production_until_purchase(self):
        # the store keeper counts only 50 kg potato on the shelf
        self.login("stores")
        system = self.rm("RM05")
        self.assertGreater(system, 240)
        self.post("/inventory/count", {"type": "rm", "qty_RM05": "50", "reason_RM05": "Moisture / weight loss"})
        cid = self.one("SELECT id FROM monthly_stock_audit WHERE counted_by='stores' AND item_id='RM05'")[0]
        self.assertEqual(self.rm("RM05"), system)                           # nothing changes until approval

        # accounts approves; the ledger falls to the physical count
        self.login("accounts")
        self.assertIn("Count differences waiting for approval", self.page("/audit/"))
        self.post(f"/audit/adjustments/{cid}")
        self.assertAlmostEqual(self.rm("RM05"), 50, places=3)
        ref = self.one("SELECT adjustment_ref FROM stock_adjustments WHERE count_id=?", cid)[0]
        self.assertEqual(self.trail(ref), [("STOCK_ADJUSTMENT_POSTED", "accounts")])
        con = self.con()
        val = {r[0]: r for r in R.run(con, "rm_valuation", R.default_params(con))["rows"]}
        con.close()
        self.assertEqual(val["RM05"][-1], "REORDER")
        self.assertIn("RM05", self.page("/inventory/"))

        # production is blocked: 120 kg needed, 50 kg in stock - and nothing is written
        b = self.plan_batches(PRODUCT, 1)[0]
        self.login("stores")
        ledger_rows = self.one("SELECT COUNT(*) FROM raw_material_stock_ledger")[0]
        msg = self.post(f"/production/{b}", self.issue_form(PRODUCT), follow=True).get_data(as_text=True)
        self.assertIn("Not enough Potato", msg)
        self.assertIn("Raise a purchase order first", msg)
        self.assertEqual(self.one("SELECT COUNT(*) FROM raw_material_stock_ledger")[0], ledger_rows)
        self.assertEqual(self.one("SELECT status FROM production_workflow WHERE batch_no=?", b)[0], "Planned")

        # purchase order + goods received -> issue now succeeds
        r = self.post("/purchases/new", self.po_form("V03", {"RM05": (500, 28.5)}))
        po = r.headers["Location"].rsplit("/", 1)[-1]
        self.post(f"/purchases/{po}", {"action": "receive", "supplier_invoice_no": "UVM/2211"})
        self.assertAlmostEqual(self.rm("RM05"), 550, places=3)
        self.post(f"/production/{b}", self.issue_form(PRODUCT))
        self.assertAlmostEqual(self.rm("RM05"), 430, places=3)
        self.assertEqual(self.one("SELECT status FROM production_workflow WHERE batch_no=?", b)[0], "Materials Issued")

        # the variance reports show the posted adjustment
        self.login("auditor")
        html = self.page("/reports/rm_stock_variance?start=2026-01-01&end=2030-12-31")
        self.assertIn(ref, html)
        self.ledgers_consistent(); self.no_duplicate_numbers()

    def test_finished_goods_shortage_keeps_order_waiting(self):
        self.login("admin")
        big = self.create_order(CUSTOMER, {"P07": 40})                    # 40 cartons of Mysore Pak; stock is far lower
        self.post(f"/orders/{big}", {"action": "verify"})
        self.login("accounts")
        page = self.page("/billing/")
        self.assertIn(big, page)
        self.assertIn("Not enough finished stock", self.post(f"/billing/dispatch/{big}", {"vehicle_no": "TN 1 A 1"}, follow=True).get_data(as_text=True))
        self.assertIsNone(self.one("SELECT 1 FROM invoices WHERE order_no=?", big))

    def test_fg_count_adjustment_reduces_sellable_stock(self):
        self.login("stores")
        bal = self.fg("P08")
        self.post("/inventory/count", {"type": "fg", "qty_P08": str(bal - 2), "reason_P08": "Damaged / rat-bitten packets"})
        cid = self.one("SELECT id FROM monthly_stock_audit WHERE counted_by='stores'")[0]
        self.login("admin")
        self.post(f"/audit/adjustments/{cid}")
        self.assertEqual(self.fg("P08"), bal - 2)
        adj = self.one("SELECT * FROM stock_adjustments WHERE count_id=?", cid)
        self.assertLess(adj["value"], 0)
        self.ledgers_consistent()


class PartialPayments(Scenario):
    def test_many_part_payments_and_reports(self):
        inv = self.one("SELECT * FROM invoices WHERE payment_status='Unpaid' AND balance_due > 3000 ORDER BY invoice_date LIMIT 1")
        no, bal = inv["invoice_no"], inv["balance_due"]
        self.login("accounts")
        paid = 0
        for amt, mode, ref in ((1000, "UPI", "UTR1"), (500, "Cash", ""), (750, "Cheque", "CHQ 004512")):
            self.post("/payments/", {"invoice_no": no, "amount": str(amt), "mode": mode, "reference": ref})
            paid += amt
            row = self.one("SELECT amount_paid, balance_due, payment_status FROM invoices WHERE invoice_no=?", no)
            self.assertAlmostEqual(row["balance_due"], round(bal - paid, 2), places=2)
            self.assertEqual(row["payment_status"], "Partially Paid")
        self.assertIn("more than the balance", self.post("/payments/", {"invoice_no": no, "amount": str(bal), "mode": "Cash"},
                                                         follow=True).get_data(as_text=True))
        self.assertIn("UTR / cheque reference", self.post("/payments/", {"invoice_no": no, "amount": "1", "mode": "NEFT", "reference": ""},
                                                          follow=True).get_data(as_text=True))
        self.assertEqual(self.one("SELECT COUNT(*) FROM customer_payments WHERE invoice_no=? AND receipt_date=?", no, date.today().isoformat())[0], 3)
        # ageing today follows the reduced balance
        con = self.con()
        today = date.today().isoformat()
        p = dict(R.default_params(con), asof=today)
        o = {r[0]: r for r in R.run(con, "overdue_invoices", p)["rows"]}
        if no in o:
            self.assertAlmostEqual(o[no][-1], round(bal - paid, 2), places=2)
        receipts = R.run(con, "receipts_register", dict(p, start=today, end=today))
        con.close()
        self.assertAlmostEqual(sum(r[4] for r in receipts["rows"] if r[3] == no), paid, places=2)
        # clear the balance exactly
        rest = self.one("SELECT balance_due FROM invoices WHERE invoice_no=?", no)[0]
        self.post("/payments/", {"invoice_no": no, "amount": str(rest), "mode": "Cash"})
        self.assertEqual(tuple(self.one("SELECT balance_due, payment_status FROM invoices WHERE invoice_no=?", no)), (0, "Paid"))
        n = self.one("SELECT COUNT(*) FROM customer_payments")[0]
        self.post("/payments/", {"invoice_no": no, "amount": "1", "mode": "Cash"})          # nothing more can be received
        self.assertEqual(self.one("SELECT COUNT(*) FROM customer_payments")[0], n)


class AllRoles(Scenario):
    """One pass per role over the main actions of the demonstration. Allowed actions succeed; the rest get 403."""
    ACTIONS = {   # action -> permission that allows it
        "create order": "orders.edit", "verify order": P.ORDER_VERIFY, "plan batch": "production.edit",
        "enter stock count": "inventory.edit", "raise PO": "purchases.edit", "record receipt": "payments.edit",
        "approve adjustment": P.AUDIT_APPROVE, "record expense": "costing.edit", "fetch market prices": "market.edit",
        "manage users": P.ADMIN_USERS,
    }

    def attempt(self, action):
        today = date.today().isoformat()
        unpaid = self.one("SELECT invoice_no FROM invoices WHERE balance_due > 10 ORDER BY invoice_no DESC LIMIT 1")[0]
        pending = self.one("SELECT order_no FROM sales_orders WHERE status='Pending Verification' LIMIT 1")
        return {
            "create order": lambda: self.post("/orders/new", {"customer_id": CUSTOMER, "channel": "Mobile App", "product_id": self.products(),
                                                               "cartons": ["1"] + ["0"] * 7}),
            "verify order": lambda: self.post(f"/orders/{pending[0] if pending else 'SO-00001'}", {"action": "verify"}),
            "plan batch": lambda: self.post("/production/plan", {"product_id": "P01", "batches": "1", "shift": "Day"}),
            "enter stock count": lambda: self.post("/inventory/count", {"type": "rm", "qty_RM10": str(T.rm_balance(self.con(), "RM10"))}),
            "raise PO": lambda: self.post("/purchases/new", self.po_form("V01", {"RM01": (10, 38)})),
            "record receipt": lambda: self.post("/payments/", {"invoice_no": unpaid, "amount": "1", "mode": "Cash"}),
            "approve adjustment": lambda: self.post("/audit/adjustments/52"),        # a matched count: allowed roles get "nothing to post"
            "record expense": lambda: self.post("/costing/expenses", {"expense_date": today, "category": "Electricity", "amount": "10",
                                                                      "gst_rate": "0", "payment_mode": "Bank", "paid_to": "TNEB"}),
            "fetch market prices": lambda: self.post("/market/recompute", {}),
            "manage users": lambda: self.post("/admin/users", {"user_id": "U02", "action": "unlock"}),
        }[action]()

    def test_each_role_only_does_its_own_job(self):
        for user, role in USERS.items():
            self.login(user)
            for action, perm in self.ACTIONS.items():
                code = self.attempt(action).status_code
                if P.has(role, perm):
                    self.assertNotEqual(code, 403, f"{user} should be able to {action}")
                else:
                    self.assertEqual(code, 403, f"{user} must not {action}")
        self.ledgers_consistent(); self.no_duplicate_numbers()

    def test_every_role_has_a_working_home_and_sidebar(self):
        for user, role in USERS.items():
            self.login(user)
            html = self.page("/dashboard")
            for section, endpoint, icon, label, key, badge in P.nav_for(role):
                self.assertIn(label.replace("&", "&amp;"), html, f"{user} sidebar {label}")
            self.assertNotIn("Phase 6", html)                    # no placeholders left anywhere
            self.assertNotIn("Phase 7", html)

    def test_no_placeholder_modules_remain(self):
        self.assertEqual(set(P.MODULES) - set(P.MODULE_ENDPOINTS), set())


class AfterTheCycle(Scenario):
    def test_reports_still_balance_after_new_transactions(self):
        DemoScenario.test_complete_order_to_audit_cycle(self)
        con = self.con()
        p = R.default_params(con)
        month = date.today().isoformat()[:7]
        start, end = R.month_range(month)
        cur = dict(start=start, end=end, month=month, asof=end)
        g = R.run(con, "gst_summary", cur)
        reg = R.run(con, "sales_register", cur)
        hsn = R.run(con, "hsn_summary", cur)
        self.assertAlmostEqual(g["totals"][g["cols"].index("Output GST")],
                               sum(reg["totals"][reg["cols"].index(c)] for c in ("CGST", "SGST", "IGST")), places=2)
        self.assertAlmostEqual(hsn["totals"][hsn["cols"].index("Total tax")], g["totals"][g["cols"].index("Output GST")], places=2)
        mv = R.run(con, "stock_movement", dict(p, start="2026-01-01", end="2030-12-31"))
        for r in mv["rows"]:
            self.assertAlmostEqual(r[3] + r[4] - r[5], r[6], places=2, msg=r[0])      # opening + in - out = closing
        # October reference figures are unchanged by new transactions
        octo = R.run(con, "gst_summary", dict(start="2026-10-01", end="2026-10-31", month="2026-10", asof="2026-10-31"))
        self.assertEqual(octo["totals"][octo["cols"].index("Output GST")], 101329.38)
        con.close()
        self.login("auditor")
        for path in (f"/audit/pack/{month}.xlsx", f"/audit/pack/{month}.pdf", "/audit/pack/2026-10.pdf"):
            r = self.c.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertGreater(len(r.data), 5000)

    def test_export_reports_command(self):
        """python export_reports.py writes the audit pack and every report (Excel + PDF) without changing data."""
        import subprocess
        out = os.path.join(self.tmp, "exports")
        before = self.one("SELECT (SELECT COUNT(*) FROM app_audit_trail) + (SELECT COUNT(*) FROM invoices)")[0]
        r = subprocess.run([sys.executable, os.path.join(os.path.dirname(HERE), "export_reports.py"), "--db", self.db, "--out", out,
                            "--month", "2026-10"], capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Output GST Rs 101,329.38", r.stdout)
        files = os.listdir(os.path.join(out, "2026-10"))
        self.assertEqual(len(files), 2 + 2 * len(R.REPORTS))
        for f in files:
            with open(os.path.join(out, "2026-10", f), "rb") as fh:
                head = fh.read(4)
            self.assertEqual(head, b"%PDF" if f.endswith(".pdf") else b"PK\x03\x04", f)
        self.assertEqual(self.one("SELECT (SELECT COUNT(*) FROM app_audit_trail) + (SELECT COUNT(*) FROM invoices)")[0], before)

    def test_backup_and_project_database_untouched(self):
        self.assertEqual(sha256(BACKUP_DB), ORIGINAL_SHA256)


if __name__ == "__main__":
    unittest.main()
