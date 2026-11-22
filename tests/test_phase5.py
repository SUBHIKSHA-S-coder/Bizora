"""Phase 5 verification: costing, real market prices (Agmarknet), genuine invoice rates and the live feed.

Agmarknet is simulated in these tests with the same TEST FIXTURE prices used by tests/test_live_prices.py
(no network, no API key). Fixture prices only ever go into a temporary copy of the database.
Run from the project folder:   python -m unittest discover -s tests -v
"""
import csv, io, os, sqlite3, sys, unittest
from datetime import date, datetime, timedelta
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)

from test_phase4 import Base                                 # noqa: E402  (temp DB copy + login/post helpers)
from test_live_prices import FakeApi                          # noqa: E402  (fixture Agmarknet API)
from services import costing as C, market as M, transactions as T   # noqa: E402
from services.db import open_read_only                        # noqa: E402

os.environ["LIVE_PRICES_PAUSE"] = "0"


class Costing(Base):
    def ro(self):
        return open_read_only(self.db)

    def test_october_cost_sheet_matches_readme(self):
        con = self.ro(); sheet = C.cost_sheet(con, "2026-10"); con.close()
        cost = {r["product_id"]: r["cost_per_packet"] for r in sheet["rows"]}
        self.assertEqual((cost["P01"], cost["P02"], cost["P03"], cost["P05"], cost["P07"], cost["P08"]), (30.80, 75.05, 40.86, 26.22, 83.97, 69.22))
        self.assertAlmostEqual(sheet["totals"]["overhead"], 390787.74, places=2)
        self.assertEqual(sheet["totals"]["packets"], 35703)
        self.assertEqual(sheet["totals"]["loss_makers"], ["Potato Chips 100 g"])
        self.assertEqual(sheet["warnings"], [])
        self.login("accounts")
        html = self.c.get("/costing/?month=2026-10").get_data(as_text=True)
        for text in ("30.80", "26.22", "83.97", "3,90,788", "Potato Chips 100 g"):
            self.assertIn(text, html)

    def test_standard_and_wastage_cost_from_sql(self):
        con = self.ro()
        rates = T.rm_avg_rates(con)
        std = sum(r[1] * rates[r[0]] for r in con.execute(
            "SELECT l.rm_id, l.qty_per_packet FROM bom_lines l JOIN bom_header h USING(bom_id) WHERE h.product_id='P05' AND h.is_active=1"))
        sheet = C.cost_sheet(con, "2026-10")
        p05 = next(r for r in sheet["rows"] if r["product_id"] == "P05")
        self.assertAlmostEqual(p05["standard_material_per_packet"], std, delta=0.02)
        self.assertAlmostEqual(p05["material_variance"], p05["material_per_packet"] - p05["standard_material_per_packet"], places=2)
        w = con.execute("SELECT SUM(material_cost * wastage_packets * 1.0 / expected_output_packets) FROM production_batches "
                        "WHERE production_date LIKE '2026-10%'").fetchone()[0]
        self.assertAlmostEqual(sheet["totals"]["wastage_cost"], w, delta=1)
        sold = con.execute("SELECT SUM(ii.qty_packets) FROM invoice_items ii JOIN invoices i USING(invoice_no) WHERE ii.product_id='P05' "
                           "AND i.invoice_date LIKE '2026-10%'").fetchone()[0]
        self.assertEqual(p05["packets_sold"], sold)
        con.close()

    def test_expense_changes_overhead(self):
        self.login("accounts")
        n = self.one("SELECT COUNT(*) FROM expenses")[0]
        r = self.post("/costing/expenses", {"category": "Electricity", "amount": "10000", "gst_rate": "0", "paid_to": "TANGEDCO",
                                            "expense_date": "2026-10-15", "payment_mode": "Bank"})
        self.assertEqual(r.status_code, 302)
        e = self.one("SELECT * FROM expenses ORDER BY rowid DESC LIMIT 1")
        self.assertEqual((e["expense_id"], e["month"], e["cost_type"], e["amount"]), ("EXP-028", "2026-10", "Manufacturing overhead", 10000.0))
        con = self.ro(); sheet = C.cost_sheet(con, "2026-10"); con.close()
        self.assertAlmostEqual(sheet["totals"]["overhead"], 400787.74, places=2)
        self.assertGreater(next(r for r in sheet["rows"] if r["product_id"] == "P01")["cost_per_packet"], 30.80)
        self.assertTrue(self.one("SELECT 1 FROM app_audit_trail WHERE action='EXPENSE_RECORDED' AND reference_no='EXP-028' AND username='accounts'"))
        future = (date.today() + timedelta(days=2)).isoformat()
        for bad, msg in ((dict(category="Bribe"), "Choose an expense category"), (dict(amount="0"), "more than zero"),
                         (dict(gst_rate="7"), "GST rate must be"), (dict(expense_date=future), "cannot be in the future"), (dict(paid_to=""), "who was paid")):
            data = dict({"category": "Electricity", "amount": "500", "gst_rate": "0", "paid_to": "X", "expense_date": "2026-10-15"}, **bad)
            self.assertIn(msg, self.post("/costing/expenses", data, follow=True).get_data(as_text=True))
        self.assertEqual(self.one("SELECT COUNT(*) FROM expenses")[0], n + 1)

    def test_who_can_record_expenses(self):
        for u in ("prod.mgr", "stores", "auditor", "sm.arun"):
            self.login(u)
            self.assertEqual(self.post("/costing/expenses", {"category": "Electricity", "amount": "1"}).status_code, 403, u)
        self.assertEqual(self.c.get("/costing/").status_code, 403)          # salesman cannot even view costing
        self.login("prod.mgr"); self.assertEqual(self.c.get("/costing/").status_code, 200)

    def test_month_without_overhead_is_flagged_not_estimated(self):
        self.login("prod.mgr"); self.post("/production/plan", {"product_id": "P01", "batches": "1", "shift": "Day"})
        b = self.one("SELECT batch_no FROM production_workflow WHERE status='Planned'")[0]
        self.login("stores"); self.post(f"/production/{b}", self.issue_form("P01"))
        self.login("prod.mgr"); self.post(f"/production/{b}", {"action": "complete", "actual_output": "200"})
        month = date.today().isoformat()[:7]
        con = self.ro(); sheet = C.cost_sheet(con, month); con.close()
        p01 = sheet["rows"][0]
        self.assertEqual((p01["overhead_per_packet"], sheet["totals"]["overhead"]), (0.0, 0))
        self.assertEqual(p01["cost_per_packet"], p01["material_per_packet"])
        self.assertTrue(sheet["warnings"] and "understated" in sheet["warnings"][0])
        self.assertIn("No manufacturing overhead is recorded", self.c.get(f"/costing/?month={month}").get_data(as_text=True))


class MarketPrices(Base):
    def setUp(self):
        super().setUp()
        self.app.config["MARKET_API"] = FakeApi()

    def basis(self):
        con = open_read_only(self.db); b = {r["rm_id"]: r for r in M.cost_basis(con)}; con.close(); return b

    def test_nothing_priced_before_real_data(self):
        b = self.basis()
        self.assertTrue(all(r["cost_basis"] == "MISSING" and r["rate_per_uom"] is None for r in b.values()))
        self.login("auditor")
        self.assertIn("No real prices stored yet", self.c.get("/market/").get_data(as_text=True))

    def test_fetch_without_key_is_explained(self):
        self.app.config.pop("MARKET_API")
        self.login("accounts")
        with mock.patch.dict(os.environ, {"DATA_GOV_IN_API_KEY": ""}):
            html = self.post("/market/fetch", {}, follow=True).get_data(as_text=True)
        self.assertIn("DATA_GOV_IN_API_KEY is not set", html)
        self.assertEqual(self.one("SELECT COUNT(*) FROM market_prices")[0], 0)

    def test_fetch_stores_dated_records_with_source(self):
        self.login("accounts")
        html = self.post("/market/fetch", {}, follow=True).get_data(as_text=True)
        self.assertIn("Fetched real Agmarknet prices: 7 new records", html)
        b = self.basis()
        self.assertEqual((b["RM05"]["cost_basis"], b["RM05"]["rate_per_uom"]), ("MARKET_REFERENCE", 28.0))
        self.assertEqual(b["RM05"]["price_date"], (date.today() - timedelta(days=1)).isoformat())
        self.assertIn("AGMARKNET", b["RM05"]["price_source"])
        for rm in ("RM01", "RM03", "RM04", "RM11", "RM15"):               # PROXY not allowed, NONE never priced
            self.assertEqual((b[rm]["cost_basis"], b[rm]["rate_per_uom"]), ("MISSING", None), rm)
        page = self.c.get("/market/").get_data(as_text=True)
        self.assertIn("28.00", page); self.assertIn("REAL DATA", page)
        self.assertTrue(self.one("SELECT 1 FROM app_audit_trail WHERE action='MARKET_PRICES_FETCHED'"))
        # re-fetch: no duplicates
        self.post("/market/fetch", {})
        self.assertEqual(self.one("SELECT COUNT(*) FROM market_prices")[0], 7)

    def test_proxy_only_when_allowed_and_labelled(self):
        self.login("accounts")
        self.post("/market/fetch", {"proxy": "1"})
        b = self.basis()
        self.assertEqual((b["RM01"]["cost_basis"], b["RM01"]["match_type"], b["RM01"]["rate_per_uom"]), ("MARKET_REFERENCE", "PROXY", 41.0))
        self.post("/market/recompute", {})                                 # without proxy -> back to MISSING
        self.assertEqual(self.basis()["RM01"]["cost_basis"], "MISSING")

    def test_csv_upload(self):
        self.login("accounts")
        buf = io.StringIO(); w = csv.writer(buf)
        w.writerow(["Sl no.", "District Name", "Market Name", "Commodity", "Variety", "Grade", "Min Price (Rs./Quintal)", "Max Price (Rs./Quintal)",
                    "Modal Price (Rs./Quintal)", "Price Date", "State"])
        w.writerow(["1", "Coimbatore", "Mettupalayam", "Potato", "Local", "FAQ", "2,500", "2,900", "2,700", date.today().strftime("%d %b %Y"), "Tamil Nadu"])
        data = {"file": (io.BytesIO(buf.getvalue().encode()), "agmarknet_potato.csv")}
        html = self.post("/market/upload", data, follow=True).get_data(as_text=True)
        self.assertIn("Imported 1 price rows", html)
        self.assertEqual(self.basis()["RM05"]["rate_per_uom"], 27.0)
        self.assertIn("Upload a .csv file", self.post("/market/upload", {"file": (io.BytesIO(b"x"), "prices.txt")}, follow=True).get_data(as_text=True))
        bad = {"file": (io.BytesIO(b"a,b\n1,2\n"), "empty.csv")}
        self.assertIn("No valid price rows", self.post("/market/upload", bad, follow=True).get_data(as_text=True))

    def test_genuine_invoice_rate_takes_priority(self):
        self.login("accounts")
        self.post("/market/fetch", {})
        form = {"rm_id": "RM05", "supplier_name": "Uzhavar Vegetable Mandi", "supplier_invoice_no": "UVM/221", "invoice_date": date.today().isoformat(),
                "rate_per_uom": "31.5", "qty": "500", "gst_rate": "0", "document_ref": "scan_UVM221.pdf"}
        self.assertIn("document reference", self.post("/market/invoice-rates", dict(form, document_ref=""), follow=True).get_data(as_text=True))
        self.assertIn("future", self.post("/market/invoice-rates", dict(form, invoice_date=(date.today() + timedelta(days=1)).isoformat()), follow=True).get_data(as_text=True))
        self.post("/market/invoice-rates", form)
        b = self.basis()["RM05"]
        self.assertEqual((b["cost_basis"], b["rate_per_uom"]), ("ACTUAL_INVOICE", 31.5))
        self.assertIn("UVM/221", b["price_source"])
        self.assertIn("already recorded", self.post("/market/invoice-rates", form, follow=True).get_data(as_text=True))
        self.assertEqual(self.one("SELECT COUNT(*) FROM actual_purchase_rates")[0], 1)
        con = open_read_only(self.db)
        p05 = next(r for r in M.product_reference_cost(con) if r["product_id"] == "P05")
        con.close()
        self.assertAlmostEqual(p05["real_priced_cost_per_packet"], round(120 * 31.5 / 300, 2))   # only potato priced; nothing invented
        self.assertIn("Refined Sunflower Oil", p05["missing_ingredients"])

    def test_mapping_changes(self):
        self.login("accounts")
        self.assertEqual(self.post("/market/mapping/RM05", {"match_type": "NONE"}).status_code, 403)
        self.login("admin")
        self.post("/market/fetch", {})
        self.post("/market/mapping/RM05", {"match_type": "NONE", "source_commodities": "Potato"})
        b = self.basis()["RM05"]
        self.assertEqual((b["cost_basis"], b["rate_per_uom"]), ("MISSING", None))
        self.assertIn("at least one Agmarknet commodity", self.post("/market/mapping/RM06", {"match_type": "EXACT", "source_commodities": ""}, follow=True).get_data(as_text=True))
        self.post("/market/mapping/RM05", {"match_type": "EXACT", "source_commodities": "Potato"})
        self.assertEqual(self.basis()["RM05"]["rate_per_uom"], 28.0)
        self.assertEqual(self.one("SELECT COUNT(*) FROM app_audit_trail WHERE action='MAPPING_UPDATED'")[0], 2)

    def test_market_permissions(self):
        for u in ("stores", "prod.mgr", "auditor"):
            self.login(u)
            self.assertEqual(self.c.get("/market/").status_code, 200, u)
            for path in ("/market/fetch", "/market/recompute", "/market/invoice-rates"):
                self.assertEqual(self.post(path, {}).status_code, 403, f"{u} {path}")
        self.login("sm.arun")
        self.assertEqual(self.c.get("/market/").status_code, 403)

    def test_ledger_rate_shown_separately(self):
        self.login("accounts"); self.post("/market/fetch", {})
        con = open_read_only(self.db); rows = {r["rm_id"]: r for r in M.ledger_vs_market(con)}; led = T.rm_avg_rates(con); con.close()
        self.assertAlmostEqual(rows["RM05"]["ledger_rate"], round(led["RM05"], 2))
        self.assertAlmostEqual(rows["RM05"]["diff_pct"], round((led["RM05"] - 28.0) * 100 / 28.0, 1), places=1)
        self.assertIsNone(rows["RM03"]["diff_pct"])                       # no real price -> no comparison


class LiveFeed(Base):
    def test_not_started(self):
        self.login("admin")
        self.assertEqual(self.c.get("/api/live-feed").get_json()["started"], False)
        self.assertIn("Not started", self.c.get("/live-feed/").get_data(as_text=True))

    def test_running_feed_is_shown_and_labelled_simulated(self):
        import live_feed
        f = live_feed.Factory(self.db, grn_delay=0, dispatch_delay=0, quiet=True)
        for _ in range(15):
            f.tick()
        f.con.close()
        self.login("admin")
        st = self.c.get("/api/live-feed").get_json()
        self.assertTrue(st["started"] and st["running"])
        self.assertGreaterEqual(st["last_hour"], 15)
        page = self.c.get("/live-feed/").get_data(as_text=True)
        self.assertIn("SIMULATED DATA", page); self.assertIn("Running", page)
        ono = self.create_order(self.one("SELECT customer_id FROM customers LIMIT 1")[0], {"P01": 1})
        j = self.c.get("/api/dashboard").get_json()
        sim = {e["ref"]: e["simulated"] for e in j["activity"]["items"]}
        self.assertIs(sim.get(ono), False)
        self.assertIn(True, sim.values())
        self.assertTrue(j["feed"]["running"])
        self.assertIn("Live feed running", self.c.get("/dashboard").get_data(as_text=True))
        # feed stops: last event over two minutes old
        con = sqlite3.connect(self.db)
        con.execute("UPDATE event_log SET event_time = ?", ((datetime.now() - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S"),))
        con.commit(); con.close()
        self.assertEqual(self.c.get("/api/live-feed").get_json()["running"], False)

    def test_live_feed_permissions(self):
        self.login("sm.arun")
        self.assertEqual(self.c.get("/live-feed/").status_code, 403)
        self.assertEqual(self.c.get("/api/live-feed").status_code, 403)
        self.assertNotIn("feed", self.c.get("/api/dashboard").get_json())
        self.login("stores")
        self.assertEqual(self.c.get("/live-feed/").status_code, 200)


if __name__ == "__main__":
    unittest.main()
