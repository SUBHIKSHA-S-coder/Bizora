"""Phase 2-3 verification (updated for Phase 4 routes and tables): authentication, sessions, role-based access, every route,
dashboard figures, database preservation and live_feed compatibility.

Every test runs on a temporary copy of order_to_audit.db. Run from the project folder:
    python -m unittest discover -s tests -v
"""
import hashlib, os, re, shutil, sqlite3, sys, tempfile, unittest
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
sys.path.insert(0, PROJECT)

from app import create_app                                  # noqa: E402
from services import permissions as P                       # noqa: E402
from services.db import open_read_only                      # noqa: E402

PROJECT_DB = os.path.join(PROJECT, "order_to_audit.db")
BACKUP_DB = os.path.join(PROJECT, "backups", "order_to_audit_original.db")
ORIGINAL_SHA256 = "ff60c141b1a654223ad84c0ecaed4eee63f37bed9c9751285c0410bd0f7b00ba"
PASSWORD = "Demo@2026"
NEW_TABLES = {"user_credentials", "auth_audit_log", "production_workflow", "app_audit_trail",                     # Phase 2-4
              "market_prices", "commodity_mapping", "rm_reference_prices", "actual_purchase_rates",               # Phase 5 (from live_prices.py)
              "stock_adjustments",                                                                                # Phase 6
              "assistant_conversations", "assistant_messages",                                                    # Phase 8
              "app_settings", "batch_overheads", "production_run_extras", "credit_notes", "offline_order_refs"}    # Phase 10
USERS = {"admin": P.ADMIN, "sm.arun": P.SALESMAN, "prod.mgr": P.PRODUCTION, "stores": P.STORE, "accounts": P.ACCOUNTANT, "auditor": P.AUDITOR}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def fingerprint(path, tables=None):
    """Schema + full content hash of every original table (anything not created by this app)."""
    con = sqlite3.connect(path)
    names = tables or [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
                       if r[0] not in NEW_TABLES]
    fp = {}
    for t in names:
        schema = con.execute("SELECT sql FROM sqlite_master WHERE name=?", (t,)).fetchone()[0]
        h = hashlib.sha256()
        for row in con.execute(f"SELECT * FROM {t} ORDER BY rowid"):
            h.update(repr(tuple(row)).encode())
        fp[t] = (schema, h.hexdigest(), con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
    seq = dict(con.execute("SELECT name, seq FROM sqlite_sequence").fetchall()) if con.execute(
        "SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone() else {}
    fp["__sqlite_sequence__"] = {k: v for k, v in seq.items() if k in names}
    con.close()
    return fp


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "t.db")
        shutil.copy(BACKUP_DB, self.db)
        self.fp_before = fingerprint(self.db)
        self.app = create_app({"DATABASE": self.db, "TESTING": True})
        self.c = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers
    def token(self, client=None):
        client = client or self.c
        html = client.get("/login").get_data(as_text=True)
        m = re.search(r'name="csrf_token" value="([^"]+)"', html)
        if m:
            return m.group(1)
        with client.session_transaction() as s:
            return s.get("csrf")

    def session_token(self, client=None):
        with (client or self.c).session_transaction() as s:
            return s["csrf"]

    def login(self, username, password=PASSWORD, client=None, next_=None):
        client = client or self.c
        tok = self.token(client)
        return client.post("/login" + (f"?next={next_}" if next_ else ""), data={"username": username, "password": password, "csrf_token": tok})

    def logout(self, client=None):
        client = client or self.c
        return client.post("/logout", data={"csrf_token": self.session_token(client)})

    def q(self, sql, *a):
        con = sqlite3.connect(self.db)
        r = con.execute(sql, a).fetchall()
        con.close()
        return r

    def assert_preserved(self):
        self.assertEqual(fingerprint(self.db), self.fp_before, "an original table changed")


# =====================================================================================
class DatabasePreservation(Base):
    def test_backup_is_byte_identical_to_original(self):
        self.assertEqual(sha256(BACKUP_DB), ORIGINAL_SHA256)

    def test_project_database_records_match_backup(self):
        """The working database may gain the two auth tables, but every original table must equal the backup."""
        self.assertEqual(fingerprint(PROJECT_DB, [t for t in fingerprint(BACKUP_DB) if not t.startswith("__")]),
                         {k: v for k, v in fingerprint(BACKUP_DB).items()})

    def test_app_only_adds_new_tables(self):
        con = sqlite3.connect(self.db)
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        con.close()
        orig = {r[0] for r in sqlite3.connect(BACKUP_DB).execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(tables - orig, NEW_TABLES)
        self.assert_preserved()

    def test_users_table_unchanged_and_no_password_column(self):
        cols = [r[1] for r in sqlite3.connect(self.db).execute("PRAGMA table_info(users)")]
        self.assertEqual(cols, ["user_id", "username", "full_name", "role", "is_active"])

    def test_read_only_connection_refuses_writes(self):
        con = open_read_only(self.db)
        with self.assertRaises(sqlite3.OperationalError):
            con.execute("UPDATE sales_orders SET status='X'")
        with self.assertRaises(sqlite3.OperationalError):
            con.execute("CREATE TABLE hack(x)")
        con.close()

    def test_full_session_of_every_role_changes_no_business_record(self):
        for u in USERS:
            self.login(u)
            for path in ["/dashboard", "/api/dashboard", "/dashboard?start=2026-08-01&end=2026-10-31", "/account/password",
                         "/admin/users", "/admin/security-log", "/admin/transactions"] + [module_url(m) for m in P.MODULES]:
                self.c.get(path)
            self.logout()
        # admin actions touch only user_credentials / auth_audit_log
        self.login("admin")
        tok = self.session_token()
        self.c.post("/admin/users", data={"csrf_token": tok, "user_id": "U03", "action": "disable"})
        self.c.post("/admin/users", data={"csrf_token": tok, "user_id": "U03", "action": "enable"})
        self.c.post("/admin/users", data={"csrf_token": tok, "user_id": "U03", "action": "reset", "temp_password": "Temp1234x"})
        self.assert_preserved()


# =====================================================================================
class PasswordStorage(Base):
    def test_hashes_only(self):
        rows = self.q("SELECT user_id, password_hash FROM user_credentials")
        self.assertEqual(len(rows), self.q("SELECT COUNT(*) FROM users")[0][0])
        for uid, h in rows:
            self.assertTrue(h.startswith(("scrypt:", "pbkdf2:")), uid)
            self.assertNotIn(PASSWORD, h)
        # the plain password appears nowhere in the database file
        with open(self.db, "rb") as f:
            self.assertNotIn(PASSWORD.encode(), f.read())

    def test_hashes_are_salted(self):
        hashes = [h for _, h in self.q("SELECT user_id, password_hash FROM user_credentials")]
        self.assertEqual(len(set(hashes)), len(hashes))   # same password, different hashes

    def test_seeding_is_idempotent(self):
        before = self.q("SELECT user_id, password_hash FROM user_credentials ORDER BY user_id")
        create_app({"DATABASE": self.db, "TESTING": True})
        self.assertEqual(self.q("SELECT user_id, password_hash FROM user_credentials ORDER BY user_id"), before)


# =====================================================================================
class Login(Base):
    def test_success_and_redirect(self):
        r = self.login("admin")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/dashboard"))
        self.assertEqual(self.c.get("/dashboard").status_code, 200)

    def test_wrong_password_and_unknown_user_same_message(self):
        a = self.login("admin", "wrong-pass1").get_data(as_text=True)
        b = self.login("nobody", "wrong-pass1").get_data(as_text=True)
        self.assertIn("Invalid username or password.", a)
        self.assertIn("Invalid username or password.", b)
        self.assertEqual(self.c.get("/dashboard").status_code, 302)

    def test_username_case_insensitive(self):
        self.assertEqual(self.login("ADMIN").status_code, 302)

    def test_csrf_required(self):
        self.c.get("/login")
        self.assertEqual(self.c.post("/login", data={"username": "admin", "password": PASSWORD}).status_code, 400)
        self.assertEqual(self.c.post("/login", data={"username": "admin", "password": PASSWORD, "csrf_token": "forged"}).status_code, 400)

    def test_lockout_after_five_failures(self):
        for i in range(5):
            self.login("stores", "bad-pass-%d" % i)
        r = self.login("stores", PASSWORD)              # right password, but locked
        self.assertIn("Too many failed attempts", r.get_data(as_text=True))
        self.assertEqual(self.c.get("/dashboard").status_code, 302)
        self.assertTrue(self.q("SELECT locked_until FROM user_credentials WHERE user_id='U03'")[0][0])
        events = [r[0] for r in self.q("SELECT event FROM auth_audit_log WHERE username='stores'")]
        self.assertIn("ACCOUNT_LOCKED", events)
        # admin unlocks
        admin = self.app.test_client()
        self.login("admin", client=admin)
        admin.post("/admin/users", data={"csrf_token": self.session_token(admin), "user_id": "U03", "action": "unlock"})
        self.assertEqual(self.login("stores").status_code, 302)

    def test_lock_expires(self):
        con = sqlite3.connect(self.db)
        con.execute("UPDATE user_credentials SET locked_until=? WHERE user_id='U04'", ((datetime.now() - timedelta(minutes=1)).isoformat(" ", "seconds"),))
        con.commit(); con.close()
        self.assertEqual(self.login("accounts").status_code, 302)

    def test_disabled_account_cannot_sign_in_and_is_signed_out(self):
        victim = self.app.test_client()
        self.login("prod.mgr", client=victim)
        self.assertEqual(victim.get("/dashboard").status_code, 200)
        self.login("admin")
        self.c.post("/admin/users", data={"csrf_token": self.session_token(), "user_id": "U02", "action": "disable"})
        self.assertEqual(victim.get("/dashboard").status_code, 302)          # existing session revoked
        self.assertIn("Invalid username or password.", self.login("prod.mgr", client=victim).get_data(as_text=True))

    def test_admin_cannot_disable_self(self):
        self.login("admin")
        r = self.c.post("/admin/users", data={"csrf_token": self.session_token(), "user_id": "U01", "action": "disable"}, follow_redirects=True)
        self.assertIn("cannot disable your own account", r.get_data(as_text=True))
        self.assertEqual(self.q("SELECT is_enabled FROM user_credentials WHERE user_id='U01'")[0][0], 1)

    def test_open_redirect_blocked(self):
        self.assertTrue(self.login("admin", next_="https://evil.example/x").headers["Location"].endswith("/dashboard"))
        self.logout()
        self.assertTrue(self.login("admin", next_="//evil.example").headers["Location"].endswith("/dashboard"))
        self.logout()
        self.assertTrue(self.login("admin", next_="/m/orders").headers["Location"].endswith("/m/orders"))

    def test_events_logged_without_passwords(self):
        self.login("admin", "Wrong-123")
        self.login("admin")
        self.logout()
        events = [r[0] for r in self.q("SELECT event FROM auth_audit_log")]
        for e in ("LOGIN_FAILED", "LOGIN_SUCCESS", "LOGOUT"):
            self.assertIn(e, events)
        blob = " ".join(str(x) for row in self.q("SELECT * FROM auth_audit_log") for x in row)
        self.assertNotIn(PASSWORD, blob); self.assertNotIn("Wrong-123", blob)


# =====================================================================================
class Sessions(Base):
    def test_logout_requires_post_and_ends_session(self):
        self.login("admin")
        self.assertEqual(self.c.get("/logout").status_code, 405)
        self.assertEqual(self.c.post("/logout", data={}).status_code, 400)        # no CSRF token
        self.assertEqual(self.logout().status_code, 302)
        self.assertEqual(self.c.get("/dashboard").status_code, 302)
        self.assertEqual(self.c.get("/api/dashboard").status_code, 401)

    def test_new_session_on_login(self):
        self.c.get("/login")
        with self.c.session_transaction() as s:
            s["planted"] = "attacker"; before = s["csrf"]
        self.login("admin")
        with self.c.session_transaction() as s:
            self.assertNotIn("planted", s)
            self.assertNotEqual(s["csrf"], before)

    def test_idle_timeout(self):
        self.login("auditor")
        with self.c.session_transaction() as s:
            s["seen"] = (datetime.now() - timedelta(minutes=31)).isoformat(timespec="seconds")
        r = self.c.get("/dashboard")
        self.assertEqual(r.status_code, 302)
        self.assertIn("SESSION_EXPIRED", [x[0] for x in self.q("SELECT event FROM auth_audit_log")])

    def test_api_polling_does_not_keep_session_alive(self):
        self.login("auditor")
        old = (datetime.now() - timedelta(minutes=20)).isoformat(timespec="seconds")
        with self.c.session_transaction() as s:
            s["seen"] = old
        self.c.get("/api/dashboard")
        with self.c.session_transaction() as s:
            self.assertEqual(s["seen"], old)

    def test_change_password_flow(self):
        other = self.app.test_client()
        self.login("accounts", client=other)
        self.login("accounts")
        tok = self.session_token()
        bad = self.c.post("/account/password", data={"csrf_token": tok, "current": "nope", "new": "Better2026", "confirm": "Better2026"}, follow_redirects=True)
        self.assertIn("Current password is incorrect", bad.get_data(as_text=True))
        weak = self.c.post("/account/password", data={"csrf_token": tok, "current": PASSWORD, "new": "short", "confirm": "short"}, follow_redirects=True)
        self.assertIn("at least 8 characters", weak.get_data(as_text=True))
        ok = self.c.post("/account/password", data={"csrf_token": tok, "current": PASSWORD, "new": "Better2026", "confirm": "Better2026"})
        self.assertEqual(ok.status_code, 302)
        self.assertEqual(self.c.get("/dashboard").status_code, 200)          # this session continues
        self.assertEqual(other.get("/dashboard").status_code, 302)           # the other session is signed out
        self.logout()
        self.assertIn("Invalid", self.login("accounts").get_data(as_text=True))
        self.assertEqual(self.login("accounts", "Better2026").status_code, 302)

    def test_admin_reset_forces_password_change(self):
        self.login("admin")
        self.c.post("/admin/users", data={"csrf_token": self.session_token(), "user_id": "U05", "action": "reset", "temp_password": "Temp4567x"})
        self.logout()
        r = self.login("auditor", "Temp4567x")
        self.assertTrue(r.headers["Location"].endswith("/account/password"))
        self.assertTrue(self.c.get("/dashboard").headers["Location"].endswith("/account/password"))
        self.c.post("/account/password", data={"csrf_token": self.session_token(), "current": "Temp4567x", "new": "Audit2026x", "confirm": "Audit2026x"})
        self.assertEqual(self.c.get("/dashboard").status_code, 200)

    def test_security_headers_and_cookie_flags(self):
        r = self.login("admin")
        cookie = r.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie); self.assertIn("SameSite=Lax", cookie)
        page = self.c.get("/dashboard")
        for h in ("Content-Security-Policy", "X-Frame-Options", "X-Content-Type-Options", "Referrer-Policy"):
            self.assertIn(h, page.headers)
        self.assertEqual(page.headers["Cache-Control"], "no-store")
        self.assertNotIn("<script>", page.get_data(as_text=True))          # no inline scripts (CSP-safe)


# =====================================================================================
# Phase 4: built modules have their own pages; the rest still use /m/<module>
BUILT_URLS = {"orders": "/orders/", "customers": "/customers/", "billing": "/billing/", "production": "/production/", "bom": "/products/",
              "inventory": "/inventory/", "purchases": "/purchases/", "suppliers": "/suppliers/", "payments": "/payments/",
              "costing": "/costing/", "market": "/market/", "livefeed": "/live-feed/", "audit": "/audit/", "reports": "/reports/",
              "assistant": "/assistant/", "forecast": "/forecast/"}
URL_MODULE = {v: k for k, v in BUILT_URLS.items()}


def module_url(m):
    return BUILT_URLS.get(m, f"/m/{m}")


def expected(role, path):
    if path in ("/dashboard", "/api/dashboard", "/account/password"):
        return 200
    if path == "/admin/users":
        return 200 if P.has(role, P.ADMIN_USERS) else 403
    if path in ("/admin/security-log", "/admin/transactions"):
        return 200 if P.has(role, P.ADMIN_SECURITY_LOG) else 403
    module = URL_MODULE.get(path) or path.split("/")[-1]
    return 200 if P.has(role, f"{module}.view") else 403


ROUTES = ["/dashboard", "/api/dashboard", "/account/password", "/admin/users", "/admin/security-log", "/admin/transactions"] + [module_url(m) for m in P.MODULES]
# parameterised Phase 4 routes - exercised for every role in tests/test_phase4.py (RouteSweep)
PHASE4_RULES = {"/customers/new", "/customers/<cid>", "/customers/<cid>/edit", "/suppliers/new", "/suppliers/<sid>/edit", "/products/<pid>",
                "/orders/new", "/orders/<order_no>", "/purchases/new", "/purchases/<po_no>", "/production/<batch_no>",
                "/inventory/ledger/<kind>/<item_id>", "/billing/invoice/<path:invoice_no>",
                "/api/live-feed",   # Phase 5 JSON status - tested in tests/test_phase5.py
                # Phase 6 - tested for every role in tests/test_phase6.py
                "/reports/<key>", "/reports/<key>/export.<fmt>", "/audit/pack/<month>.<fmt>", "/billing/pdf/<path:invoice_no>", "/inventory/count",
                "/assistant/log",   # Phase 8 - tested for every role in tests/test_phase8.py
                # Phase 10 - public by design, tested in tests/test_benchmark.py: the service worker script, and the
                # signed, expiring invoice-PDF link sent to customers on WhatsApp (an unsigned or edited token is a 404)
                "/sw.js", "/billing/share/<token>"}


class RoleAccess(Base):
    def test_every_route_for_every_role(self):
        results = {}
        for user, role in USERS.items():
            self.login(user)
            for path in ROUTES:
                code = self.c.get(path).status_code
                results[(user, path)] = code
                self.assertEqual(code, expected(role, path), f"{user} {path}")
            self.logout()
        # each role gets a different, non-empty set of screens
        allowed = {u: frozenset(p for p in ROUTES if results[(u, p)] == 200) for u in USERS}
        self.assertEqual(len(set(allowed.values())), len(USERS))
        self.assertEqual(allowed["admin"], frozenset(ROUTES))

    def test_every_registered_route_is_covered(self):
        """Any GET route added later must be added to this test."""
        rules = {r.rule for r in self.app.url_map.iter_rules() if "GET" in r.methods and r.endpoint != "static"}
        covered = set(ROUTES) | PHASE4_RULES | {"/", "/login", "/health", "/m/<module>"}
        self.assertEqual(rules - covered, set())

    def test_anonymous_access(self):
        for path in ROUTES:
            r = self.c.get(path)
            if path.startswith("/api/"):
                self.assertEqual(r.status_code, 401)
            else:
                self.assertEqual(r.status_code, 302, path)
                self.assertIn("/login", r.headers["Location"])
        self.assertEqual(self.c.get("/health").status_code, 200)
        self.assertEqual(self.c.get("/").status_code, 302)

    def test_unknown_module(self):
        self.login("admin")
        self.assertIn(self.c.get("/m/hacking").status_code, (403, 404))

    def test_old_module_links_redirect_to_built_screens(self):
        self.login("admin")
        for m, url in BUILT_URLS.items():
            r = self.c.get(f"/m/{m}")
            self.assertEqual((r.status_code, r.headers["Location"]), (302, url))

    def test_admin_post_forbidden_for_other_roles(self):
        for user in ("accounts", "auditor", "sm.arun"):
            self.login(user)
            r = self.c.post("/admin/users", data={"csrf_token": self.session_token(), "user_id": "U01", "action": "disable"})
            self.assertEqual(r.status_code, 403, user)
            self.logout()
        self.assertEqual(self.q("SELECT is_enabled FROM user_credentials WHERE user_id='U01'")[0][0], 1)
        self.assertTrue(self.q("SELECT COUNT(*) FROM auth_audit_log WHERE event='ACCESS_DENIED'")[0][0] >= 3)

    def test_sidebar_matches_permissions(self):
        for user, role in USERS.items():
            self.login(user)
            html = self.c.get("/dashboard").get_data(as_text=True)
            for m in P.MODULES:
                self.assertEqual(f'href="{module_url(m)}"' in html, P.has(role, f"{m}.view"), f"{user} {m}")
            self.assertEqual('href="/admin/users"' in html, P.has(role, P.ADMIN_USERS))
            self.logout()

    def test_auditor_is_read_only(self):
        perms = P.ROLE_PERMISSIONS[P.AUDITOR]
        self.assertFalse([p for p in perms if p.endswith(".edit") or p in (P.ADMIN_USERS, "orders.verify", "audit.approve_adjustment")])


# =====================================================================================
OCT = "start=2026-10-01&end=2026-10-31"


class Dashboard(Base):
    def api(self, user, qs=OCT):
        self.login(user)
        j = self.c.get("/api/dashboard?" + qs).get_json()
        self.logout()
        return j

    def test_october_figures_match_readme_and_sql(self):
        j = self.api("admin")
        s, p, r = j["sales"], j["production"], j["receivables"]
        self.assertAlmostEqual(s["taxable"], 2026585.40, places=2)
        self.assertAlmostEqual(s["gst"], 101329.38, places=2)
        self.assertEqual(s["invoices"], 166)
        self.assertEqual((p["output"], p["expected"], p["batches"], p["wastage"]), (35703, 37240, 186, 1537))
        self.assertAlmostEqual(p["material_cost"], 1196317, delta=1)
        self.assertEqual(s["orders"], self.q("SELECT COUNT(*) FROM sales_orders WHERE order_date BETWEEN '2026-10-01' AND '2026-10-31'")[0][0])
        self.assertAlmostEqual(r["outstanding"], 2374427, places=0)
        self.assertAlmostEqual(r["outstanding"], r["not_due"] + r["overdue"], places=2)
        self.assertEqual(j["period"]["latest_data_date"], "2026-10-31")
        self.assertEqual(sum(j["sales"]["trend"]["orders"]), s["orders"])
        self.assertAlmostEqual(sum(j["sales"]["trend"]["sales"]), s["taxable"], places=1)

    def test_inventory_alerts_from_ledger(self):
        j = self.api("stores")
        bal = dict(self.q("SELECT rm_id, balance_qty FROM raw_material_stock_ledger WHERE id IN (SELECT MAX(id) FROM raw_material_stock_ledger GROUP BY rm_id)"))
        below = {rm for rm, lvl in self.q("SELECT rm_id, reorder_level FROM raw_materials") if bal.get(rm, 0) < lvl}
        self.assertEqual({a["rm_id"] for a in j["inventory"]["rm_alerts"]}, below)

    def test_recent_orders_are_latest_records(self):
        j = self.api("admin")
        latest = [r[0] for r in self.q("SELECT order_no FROM sales_orders ORDER BY order_date DESC, order_time DESC, order_no DESC LIMIT 8")]
        self.assertEqual([o["order_no"] for o in j["recent_orders"]], latest)

    def test_salesman_sees_only_own_territory(self):
        j = self.api("sm.arun")
        self.assertEqual(set(j["sections"]), {"sales", "receivables"})
        for k in ("production", "inventory", "activity"):
            self.assertNotIn(k, j)
        own = {r[0] for r in self.q("SELECT order_no FROM sales_orders WHERE salesman_id='S01'")}
        self.assertTrue(j["recent_orders"] and {o["order_no"] for o in j["recent_orders"]} <= own)
        taxable = self.q("SELECT SUM(i.taxable_value) FROM invoices i JOIN sales_orders o USING(order_no) WHERE o.salesman_id='S01' "
                         "AND i.invoice_date BETWEEN '2026-10-01' AND '2026-10-31'")[0][0]
        self.assertAlmostEqual(j["sales"]["taxable"], taxable, places=2)
        out = self.q("SELECT SUM(i.balance_due) FROM invoices i JOIN customers c USING(customer_id) WHERE c.salesman_id='S01' AND i.balance_due>0")[0][0]
        self.assertAlmostEqual(j["receivables"]["outstanding"], out, places=2)
        self.assertLess(j["sales"]["taxable"], self.api("admin")["sales"]["taxable"])

    def test_sections_by_role(self):
        want = {"admin": {"sales", "production", "inventory", "receivables", "activity"},
                "auditor": {"sales", "production", "inventory", "receivables", "activity"},
                "prod.mgr": {"production", "inventory", "activity"}, "stores": {"production", "inventory", "activity"},
                "accounts": {"sales", "inventory", "receivables", "activity"}, "sm.arun": {"sales", "receivables"}}
        for user, sections in want.items():
            j = self.api(user)
            self.assertEqual(set(j["sections"]), sections, user)
            kpi_keys = {k["key"] for k in j["kpis"]}
            self.assertEqual("sales_taxable" in kpi_keys, "sales" in sections, user)
            self.assertEqual("output" in kpi_keys, "production" in sections, user)
            self.assertEqual("rm_value" in kpi_keys, "inventory" in sections, user)
            self.assertEqual("outstanding" in kpi_keys, "receivables" in sections, user)

    def test_page_shows_real_numbers(self):
        self.login("admin")
        html = self.c.get("/dashboard?" + OCT).get_data(as_text=True)
        for text in ("20,26,585", "1,01,329", "35,703", "1,537", "23,74,427"):
            self.assertIn(text, html)

    def test_invalid_dates_fall_back(self):
        latest = "2026-10-31"
        j = self.api("admin", "start=abc&end=xyz")                       # garbage -> last 30 days of data
        self.assertEqual((j["period"]["start"], j["period"]["end"]), ("2026-10-02", latest))
        j = self.api("admin", "start=2026-10-31&end=2026-10-01")         # reversed -> 30 days ending at end
        self.assertEqual((j["period"]["start"], j["period"]["end"]), ("2026-09-02", "2026-10-01"))
        j = self.api("admin", "start=2020-01-01&end=2026-10-31")         # over a year -> 30 days
        self.assertEqual(j["period"]["start"], "2026-10-02")
        j = self.api("admin", "start=2026-08-01&end=2026-10-31")         # valid range kept
        self.assertEqual((j["period"]["start"], j["period"]["end"]), ("2026-08-01", latest))

    def test_activity_uses_existing_records_without_event_log(self):
        j = self.api("admin")
        self.assertEqual(j["activity"]["source"], "records")
        self.assertEqual(len(j["activity"]["items"]), 12)


# =====================================================================================
class LiveFeedCompatibility(Base):
    def test_dashboard_reads_live_feed_events(self):
        import live_feed
        f = live_feed.Factory(self.db, grn_delay=0, dispatch_delay=0, quiet=True)
        for _ in range(25):
            f.tick()
        f.con.close()
        self.login("admin")
        j = self.c.get("/api/dashboard").get_json()
        self.assertEqual(j["activity"]["source"], "event_log")
        self.assertEqual(j["period"]["latest_data_date"], datetime.now().date().isoformat())
        self.assertEqual(self.c.get("/dashboard").status_code, 200)
        # auth tables untouched by the feed
        self.assertEqual(self.q("SELECT COUNT(*) FROM user_credentials")[0][0], 9)

    def test_live_prices_schema_alongside(self):
        import live_prices
        live_prices.connect(self.db).close()
        self.login("admin")
        self.assertEqual(self.c.get("/market/").status_code, 200)       # Phase 5: real screen (old /m/market redirects here)
        self.assertEqual(self.c.get("/dashboard").status_code, 200)


if __name__ == "__main__":
    unittest.main()
