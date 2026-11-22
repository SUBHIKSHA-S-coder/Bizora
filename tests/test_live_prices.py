"""Offline tests for live_prices.py (no network, no API key).
The price numbers below are TEST FIXTURES ONLY - they exercise the code on a temporary
copy of the database and are never written to the real order_to_audit.db.
Run from the project folder:  python -m unittest tests.test_live_prices -v"""
import csv, glob, os, shutil, sqlite3, sys, tempfile, unittest
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
sys.path.insert(0, PROJECT)
import live_prices as lp  # noqa: E402

TODAY = date.today()
D = lambda n: (TODAY - timedelta(days=n)).strftime("%d/%m/%Y")

FIXTURE = [  # shaped like data.gov.in Agmarknet records (lower-case API field names)
    {"state": "Tamil Nadu", "district": "Coimbatore", "market": "Mettupalayam", "commodity": "Potato", "variety": "Local",
     "grade": "FAQ", "arrival_date": D(1), "min_price": "2400", "max_price": "2800", "modal_price": "2600"},
    {"state": "Tamil Nadu", "district": "Nilgiris", "market": "Ooty", "commodity": "Potato", "variety": "Ooty",
     "grade": "FAQ", "arrival_date": D(1), "min_price": "2800", "max_price": "3200", "modal_price": "3000"},
    {"state": "Tamil Nadu", "district": "Dindigul", "market": "Oddanchatram", "commodity": "Potato", "variety": "Local",
     "grade": "FAQ", "arrival_date": D(1), "min_price": "2600", "max_price": "3000", "modal_price": "2800"},
    {"state": "Tamil Nadu", "district": "Coimbatore", "market": "Mettupalayam", "commodity": "Potato", "variety": "Local",
     "grade": "FAQ", "arrival_date": D(3), "min_price": "2000", "max_price": "2200", "modal_price": "2100"},  # older day
    {"state": "Tamil Nadu", "district": "Coimbatore", "market": "Pollachi", "commodity": "Banana - Green", "variety": "Nendran",
     "grade": "FAQ", "arrival_date": D(1), "min_price": "3000", "max_price": "3600", "modal_price": "3300"},
    {"state": "Tamil Nadu", "district": "Coimbatore", "market": "Pollachi", "commodity": "Banana - Green", "variety": "Poovan",
     "grade": "FAQ", "arrival_date": D(1), "min_price": "1500", "max_price": "1900", "modal_price": "1700"},
    {"state": "Tamil Nadu", "district": "Erode", "market": "Erode", "commodity": "Rice", "variety": "Ponni",
     "grade": "FAQ", "arrival_date": D(1), "min_price": "3800", "max_price": "4400", "modal_price": "4100"},
    {"state": "Tamil Nadu", "district": "Erode", "market": "Erode", "commodity": "Rice", "variety": "Ponni",
     "grade": "FAQ", "arrival_date": "bad-date", "min_price": "1", "max_price": "1", "modal_price": "1"},  # unparseable
]


class FakeApi(lp.Api):
    """Answers only for the 'filters[state.keyword]' spelling, to test filter-style fallback."""
    def __init__(self):
        super().__init__("TEST-KEY", "test-resource"); self.calls = []

    def get(self, filters=None, limit=500, offset=0, style=None):
        self.calls.append(style)
        if style != "{f}.keyword":
            return {"records": [], "total": 0}
        f = filters or {}
        recs = [r for r in FIXTURE if all(r.get(k, "").lower() == str(v).lower() for k, v in f.items())]
        return {"records": recs[offset:offset + limit], "total": len(recs)}


class IgnoringFilterApi(lp.Api):
    """Simulates an API that ignores unknown filter keys and returns every record."""
    def __init__(self):
        super().__init__("TEST-KEY", "test-resource")

    def get(self, filters=None, limit=500, offset=0, style=None):
        return {"records": FIXTURE[offset:offset + limit], "total": len(FIXTURE)}


class LivePricesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "t.db")
        shutil.copy(os.path.join(PROJECT, "order_to_audit.db"), self.db)
        self.con = lp.connect(self.db)

    def tearDown(self):
        self.con.close(); shutil.rmtree(self.tmp)

    def basis(self):
        return {r["rm_id"]: dict(r) for r in self.con.execute("SELECT * FROM v_rm_cost_basis")}

    def test_fetch_compute_without_proxy(self):
        api = FakeApi()
        lp.cmd_fetch(self.con, api, "Tamil Nadu", False)
        self.assertEqual(api.style, "{f}.keyword")
        n = self.con.execute("SELECT COUNT(*) FROM market_prices").fetchone()[0]
        self.assertEqual(n, 7)  # the unparseable row is rejected
        lp.compute_reference(self.con, "Tamil Nadu", False, allow_proxy=False)
        b = self.basis()
        # Potato: latest day only, median of 2600/3000/2800 = 2800 Rs/qtl -> 28.00 Rs/kg
        self.assertEqual(b["RM05"]["cost_basis"], "MARKET_REFERENCE")
        self.assertEqual(b["RM05"]["rate_per_uom"], 28.0)
        self.assertEqual(b["RM05"]["price_date"], (TODAY - timedelta(days=1)).isoformat())
        # Banana: Nendran variety preferred -> 33.00
        self.assertEqual(b["RM06"]["rate_per_uom"], 33.0)
        # Rice flour is PROXY -> MISSING unless --allow-proxy
        self.assertEqual(b["RM01"]["cost_basis"], "MISSING")
        # Never-available items stay MISSING with no rate
        for rm in ("RM03", "RM04", "RM11", "RM12", "RM13", "RM14", "RM15", "RM07", "RM08"):
            self.assertEqual(b[rm]["cost_basis"], "MISSING", rm)
            self.assertIsNone(b[rm]["rate_per_uom"], rm)
        # Re-fetch must not duplicate records
        lp.cmd_fetch(self.con, FakeApi(), "Tamil Nadu", False)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM market_prices").fetchone()[0], 7)

    def test_unfiltered_api_response_is_not_mislabelled(self):
        lp.cmd_fetch(self.con, IgnoringFilterApi(), "Tamil Nadu", False)
        rows = self.con.execute("SELECT commodity, COUNT(*) FROM market_prices GROUP BY commodity").fetchall()
        self.assertEqual(dict(rows), {"Potato": 4, "Banana - Green": 2, "Rice": 1})

    def test_proxy_is_labelled(self):
        lp.cmd_fetch(self.con, FakeApi(), "Tamil Nadu", False)
        lp.compute_reference(self.con, "Tamil Nadu", False, allow_proxy=True)
        b = self.basis()
        self.assertEqual(b["RM01"]["cost_basis"], "MARKET_REFERENCE")
        self.assertEqual(b["RM01"]["match_type"], "PROXY")
        self.assertEqual(b["RM01"]["rate_per_uom"], 41.0)

    def test_actual_invoice_has_priority(self):
        lp.cmd_fetch(self.con, FakeApi(), "Tamil Nadu", False)
        lp.compute_reference(self.con, "Tamil Nadu", False, allow_proxy=False)
        path = os.path.join(self.tmp, "actuals.csv")
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["rm_id", "invoice_date", "supplier_name", "supplier_invoice_no", "qty", "uom", "rate_per_uom", "gst_rate", "document_ref"])
            w.writerow(["RM05", TODAY.isoformat(), "Test Supplier", "TEST/001", "500", "kg", "31.5", "0", "scan-001.pdf"])
        lp.cmd_import_actuals(self.con, path)
        b = self.basis()
        self.assertEqual(b["RM05"]["cost_basis"], "ACTUAL_INVOICE")
        self.assertEqual(b["RM05"]["rate_per_uom"], 31.5)
        self.assertEqual(lp.latest_rate_for_feed(self.con, "RM05")[0], 31.5)

    def test_feed_rate_respects_dates(self):
        lp.cmd_fetch(self.con, FakeApi(), "Tamil Nadu", False)
        lp.compute_reference(self.con, "Tamil Nadu", False, allow_proxy=False)
        self.assertEqual(lp.latest_rate_for_feed(self.con, "RM05")[0], 28.0)
        # a PO dated before the price existed must not use it
        self.assertEqual(lp.latest_rate_for_feed(self.con, "RM05", TODAY - timedelta(days=10)), (None, None))
        self.assertEqual(lp.latest_rate_for_feed(self.con, "RM11"), (None, None))  # packing: no real price

    def test_csv_import_agmarknet_headers(self):
        path = os.path.join(self.tmp, "agm.csv")
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Sl no.", "District Name", "Market Name", "Commodity", "Variety", "Grade",
                        "Min Price (Rs./Quintal)", "Max Price (Rs./Quintal)", "Modal Price (Rs./Quintal)", "Price Date", "State"])
            w.writerow(["1", "Coimbatore", "Mettupalayam", "Potato", "Local", "FAQ", "2,500", "2,900", "2,700",
                        (TODAY - timedelta(days=1)).strftime("%d %b %Y"), "Tamil Nadu"])
        lp.cmd_from_csv(self.con, path, "manual")
        lp.compute_reference(self.con, "Tamil Nadu", False, False)
        self.assertEqual(self.basis()["RM05"]["rate_per_uom"], 27.0)

    def test_product_cost_view_and_export(self):
        lp.cmd_fetch(self.con, FakeApi(), "Tamil Nadu", False)
        lp.compute_reference(self.con, "Tamil Nadu", False, False)
        r = dict(self.con.execute("SELECT * FROM v_product_reference_cost WHERE product_id='P05'").fetchone())
        # Potato chips: only potato is real-priced: 120 kg * 28 / 300 packets = 11.20
        self.assertEqual(r["real_priced_cost_per_packet"], 11.2)
        self.assertIn("Refined Sunflower Oil", r["missing_ingredients"])
        out = os.path.join(self.tmp, "exp")
        lp.cmd_export(self.con, out)
        self.assertTrue(glob.glob(os.path.join(out, "market_prices_*.csv")))

    def test_live_feed_uses_and_labels_real_rate(self):
        lp.cmd_fetch(self.con, FakeApi(), "Tamil Nadu", False)
        lp.compute_reference(self.con, "Tamil Nadu", False, False)
        self.con.commit(); self.con.close()
        import live_feed
        f = live_feed.Factory(self.db, grn_delay=0, dispatch_delay=0, quiet=True)
        f.rm_stock["RM05"] = 0  # force a potato reorder
        from datetime import datetime
        f.reorder(datetime.now(), live=True); f.con.commit()
        row = f.con.execute("SELECT rate, rate_source FROM purchase_order_items WHERE rm_id='RM05' ORDER BY rowid DESC LIMIT 1").fetchone()
        self.assertEqual(row[0], 28.0)
        self.assertTrue(row[1].startswith("MARKET_REFERENCE"))
        packing = f.con.execute("SELECT DISTINCT rate_source FROM purchase_order_items WHERE rm_id LIKE 'RM1%' AND rm_id IN ('RM11','RM12','RM13','RM14','RM15')").fetchall()
        self.assertTrue(all(p[0] == "SIMULATED" for p in packing))
        f.con.close()
        self.con = sqlite3.connect(self.db)


if __name__ == "__main__":
    unittest.main()
