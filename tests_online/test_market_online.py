"""Phase 7 - ONLINE tests for real Agmarknet market prices (data.gov.in).

Kept apart from tests/ on purpose: the main suite must pass with no internet and no API key.
These tests call the real API, so they need both:

    set DATA_GOV_IN_API_KEY=your-key          (Windows; on Linux/macOS: export DATA_GOV_IN_API_KEY=your-key)
    python -m unittest discover -s tests_online -v

Without a key every test is skipped (reported as 'skipped', never as passed).
They work on a temporary copy of the original database; order_to_audit.db is never touched.
Real prices change daily, so the tests check structure and honesty rules, not particular rupee values.
"""
import os, shutil, socket, sqlite3, sys, tempfile, unittest
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
sys.path.insert(0, PROJECT)

import live_prices as LP                 # noqa: E402
from app import create_app               # noqa: E402
from services import market as M         # noqa: E402

KEY = os.environ.get("DATA_GOV_IN_API_KEY", "").strip()
BACKUP_DB = os.path.join(PROJECT, "backups", "order_to_audit_original.db")
USER = {"user_id": "U07", "username": "online-test", "role": "Admin"}


def online():
    try:
        socket.create_connection(("api.data.gov.in", 443), timeout=8).close()
        return True
    except OSError:
        return False


REASON = "DATA_GOV_IN_API_KEY is not set" if not KEY else ("api.data.gov.in cannot be reached" if not online() else "")


@unittest.skipIf(REASON, REASON or "ok")
class LiveAgmarknet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.db = os.path.join(cls.tmp, "online.db")
        shutil.copy(BACKUP_DB, cls.db)
        create_app({"DATABASE": cls.db, "TESTING": True})      # creates the app's own tables in the copy
        cls.api = LP.Api(KEY, os.environ.get("DATA_GOV_IN_RESOURCE_ID", LP.DEFAULT_RESOURCE_ID))
        cls.added, cls.log = M.fetch(cls.db, USER, national=False, allow_proxy=False)
        if cls.added == 0:                 # Tamil Nadu markets may not have reported today: try the national data once
            cls.added, cls.log = M.fetch(cls.db, USER, national=True, allow_proxy=False)
        print("\n" + cls.log)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def con(self):
        c = sqlite3.connect(self.db); c.row_factory = sqlite3.Row; return c

    def test_1_api_answers_with_parseable_records(self):
        data = self.api.get(limit=5)
        recs = data.get("records", [])
        self.assertTrue(recs, "the resource returned no records - check DATA_GOV_IN_RESOURCE_ID")
        self.assertTrue(all(LP.normalise(r) for r in recs), "a record could not be parsed")

    def test_2_fetch_stored_dated_records_with_source(self):
        con = self.con()
        rows = con.execute("SELECT * FROM market_prices").fetchall()
        self.assertGreater(len(rows), 0, "no prices stored - markets may not have reported recently; try again later")
        for r in rows:
            self.assertTrue(r["arrival_date"], "every price must carry its market date")
            self.assertLessEqual(r["arrival_date"], (date.today() + timedelta(days=1)).isoformat(), "price dated in the future")
            self.assertGreater(r["modal_price"], 0)
            self.assertTrue(r["source"])
        con.close()

    def test_3_no_duplicates_on_refetch(self):
        con = self.con(); n = con.execute("SELECT COUNT(*) FROM market_prices").fetchone()[0]; con.close()
        M.fetch(self.db, USER, national=False, allow_proxy=False)
        con = self.con(); m = con.execute("SELECT COUNT(*) FROM market_prices").fetchone()[0]; con.close()
        self.assertGreaterEqual(m, n)
        con = self.con()
        dup = con.execute("SELECT COUNT(*) FROM (SELECT COUNT(*) c FROM market_prices "
                          "GROUP BY arrival_date, state, district, market, commodity, variety, grade HAVING c > 1)").fetchone()[0]
        con.close()
        self.assertEqual(dup, 0)

    def test_4_unmapped_ingredients_stay_missing(self):
        con = self.con()
        basis = {r["rm_id"]: r for r in M.cost_basis(con)}
        none = [r[0] for r in con.execute("SELECT rm_id FROM commodity_mapping WHERE match_type='NONE'")]
        con.close()
        self.assertTrue(none)
        for rm in none:                                   # packing materials, salt mix ... are never priced from the market
            self.assertEqual((basis[rm]["cost_basis"], basis[rm]["rate_per_uom"]), ("MISSING", None), rm)
        for rm, b in basis.items():
            if b["cost_basis"] == "MARKET_REFERENCE":
                self.assertTrue(b["price_date"] and b["price_source"], rm)
                self.assertGreater(b["rate_per_uom"], 0, rm)

    def test_5_project_database_untouched(self):
        self.assertNotEqual(os.path.abspath(self.db), os.path.join(PROJECT, "order_to_audit.db"))


@unittest.skipUnless(not KEY, "a key is set - the no-key behaviour is covered offline in tests/test_phase5.py")
class WithoutKey(unittest.TestCase):
    def test_clear_message_without_key(self):
        tmp = tempfile.mkdtemp()
        try:
            db = os.path.join(tmp, "t.db"); shutil.copy(BACKUP_DB, db); M.init(db)
            with self.assertRaises(M.FetchError) as e:
                M.fetch(db, USER)
            self.assertIn("DATA_GOV_IN_API_KEY", str(e.exception))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
