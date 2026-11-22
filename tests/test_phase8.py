"""Phase 8 - BIZORA rebranding and the AI Business Assistant.

  Branding        BIZORA name, logo, browser title and document footers on every screen; no old name left
  Understanding   intent detection on the example questions, paraphrases and typos; periods, top-N, names;
                  safety rules (write requests, raw SQL, passwords) always win over the classifier
  Answers         every figure the assistant gives is checked against a direct SQL query on the same data
  Roles           the assistant follows the same permission matrix as the screens; salesmen see only their territory
  Security        read-only connection with an SQLite authorizer; SQL validator; nothing but the chat tables ever change;
                  CSRF, sign-in and input limits; no HTML injection
  History         conversations are kept per user and cannot be opened by anyone else; every question is in the log
  LiveData        answers change immediately when new transactions are made in the app
"""
import hashlib, os, re, sqlite3, sys, unittest
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from services import assistant as A, nlp, permissions as P               # noqa: E402
from services.db import open_assistant                                    # noqa: E402
from test_phase23 import USERS                                            # noqa: E402
from test_phase4 import Base                                              # noqa: E402

TODAY = date.today()
P_ITEMS = [("P01", "Murukku 200 g"), ("P02", "Murukku 500 g"), ("P05", "Potato Chips 100 g"), ("P06", "Banana Chips 200 g"), ("P07", "Mysore Pak 250 g")]
M_ITEMS = [("RM03", "Refined Sunflower Oil"), ("RM05", "Potato (raw)"), ("RM06", "Raw Banana (Nendran)"), ("RM11", "Printed Pouch 200 g")]


class Chat(Base):
    def ask(self, q, conv=None, expect=200):
        with self.c.session_transaction() as s:
            tok = s["csrf"]
        r = self.c.post("/api/assistant/ask", json={"question": q, "conversation_id": conv}, headers={"X-CSRF-Token": tok})
        self.assertEqual(r.status_code, expect, q)
        return r.get_json()

    def text(self, j):
        return " ".join(j["response"]["text"]).replace("**", "")

    def snapshot(self):
        con = sqlite3.connect(self.db); out = {}
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN "
                                "('auth_audit_log','user_credentials','sqlite_sequence','assistant_messages','assistant_conversations')"):
            h = hashlib.sha256()
            for row in con.execute(f"SELECT * FROM {t} ORDER BY rowid"):
                h.update(repr(tuple(row)).encode())
            out[t] = h.hexdigest()
        con.close(); return out


# =========================================================================================== branding
class Branding(Chat):
    def test_name_logo_and_title(self):
        html = self.c.get("/login").get_data(as_text=True)
        self.assertIn("BIZORA – Smart Manufacturing Management System", html)
        self.assertIn("Intelligent Manufacturing &amp; Business Management", html)
        logo = self.c.get("/static/img/bizora-logo.svg")
        self.assertEqual(logo.status_code, 200)
        self.assertIn(b"<svg", logo.data)
        for user in USERS:
            self.login(user)
            for path in ("/dashboard", "/assistant/"):
                page = self.c.get(path).get_data(as_text=True)
                self.assertIn("<title>", page)
                self.assertIn("BIZORA", page)
                self.assertIn("bizora-logo.svg", page)
                self.assertNotIn("Order-to-Audit", page, f"{user} {path}")

    def test_documents_carry_the_new_name(self):
        self.login("auditor")
        pdf = self.c.get("/reports/gst_summary/export.pdf").data
        self.assertIn(b"BIZORA", pdf)
        self.assertNotIn(b"Order-to-Audit", pdf)


# =========================================================================================== understanding
class Understanding(unittest.TestCase):
    def intent(self, q):
        return nlp.understand(q, TODAY, P_ITEMS, M_ITEMS, [("C008", "Bharath Super Market"), ("C001", "Sakthi Stores")])["intent"]

    def test_the_seven_example_questions(self):
        for q, want in (("What are today's sales?", "sales_summary"), ("Which products are low in stock?", "low_stock"),
                        ("Who are my top 5 customers?", "top_customers"), ("What is my pending payment?", "outstanding"),
                        ("Which product gives maximum profit?", "product_profit"), ("How many orders are pending?", "pending_orders"),
                        ("Which raw materials should I purchase?", "purchase_recommendation")):
            self.assertEqual(self.intent(q), want, q)

    def test_paraphrases_and_typos(self):
        """Questions NOT in the training examples - different words, order and spelling."""
        cases = {
            "sales_summary": ["how much revenue did we generate in september", "total invoiced value last week", "sales figures for 2026-10-15",
                              "how much money did we bill yesterday", "what was the turnover in october"],
            "pending_orders": ["any orders still waiting", "list the open sales orders", "orders not dispatched yet", "how many orders await approval"],
            "low_stock": ["what items are running short", "show stock alerts", "anything below reorder level?", "which goods are out of stock"],
            "top_customers": ["top 3 buyers this month", "who buys the most from us", "biggest customers in october", "best clients by revenue"],
            "outstanding": ["outstandng amount", "how much money is due from customers", "which customers have not paid", "show overdue invoices"],
            "product_profit": ["which snack is most profitable", "margin per packet for each product", "which products are making losses", "profit by item"],
            "purchase_recommendation": ["what should we order this week", "suggest what to buy", "reorder plan for raw materials", "what do i need to procure"],
            "top_products": ["fastest selling snacks", "which item sold the most packets", "best sellers last month", "most popular products in october"],
            "production_summary": ["how many packets did we make in october", "wastage last month", "what was the yield in september", "batches produced this week"],
            "gst_summary": ["gst for last month", "how much output tax", "input tax credit in october", "tax payable this month"],
            "item_stock": ["how much potato do we have", "stock of murukku 200", "sunflower oil balance", "how many potato chps are in stock"],
            "supplier_payables": ["what do we owe our vendors", "unpaid supplier bills", "which suppliers should we pay"],
            "business_overview": ["give me a summary of the business", "how are things going overall"],
        }
        total = ok = 0
        misses = []
        for want, qs in cases.items():
            for q in qs:
                total += 1
                got = self.intent(q)
                ok += got == want
                if got != want:
                    misses.append((q, want, got))
        self.assertGreaterEqual(ok / total, 0.92, misses)

    def test_periods(self):
        t = date(2026, 11, 22)
        p = lambda q: nlp.parse_period(q, t)[:3]
        self.assertEqual(p("sales today"), (t, t, "today"))
        self.assertEqual(p("sales yesterday")[0], date(2026, 11, 21))
        self.assertEqual(p("sales last month")[:2], (date(2026, 10, 1), date(2026, 10, 31)))
        self.assertEqual(p("sales in october")[:2], (date(2026, 10, 1), date(2026, 10, 31)))
        self.assertEqual(p("sales in december")[:2], (date(2025, 12, 1), date(2025, 12, 31)))      # most recent December
        self.assertEqual(p("sales in september 2026")[:2], (date(2026, 9, 1), date(2026, 9, 30)))
        self.assertEqual(p("sales last 7 days")[:2], (date(2026, 11, 16), t))
        self.assertEqual(p("sales on 15 oct")[:2], (date(2026, 10, 15), date(2026, 10, 15)))
        self.assertEqual(p("sales on 2026-10-15")[:2], (date(2026, 10, 15), date(2026, 10, 15)))
        self.assertEqual(p("sales this month")[:2], (date(2026, 11, 1), t))
        self.assertEqual(nlp.parse_period("top customers", t)[3], False)

    def test_top_n_and_names(self):
        self.assertEqual(nlp.top_n("top 3 customers"), 3)
        self.assertEqual(nlp.top_n("top ten customers"), 10)
        self.assertEqual(nlp.top_n("best customers"), 5)
        u = lambda q: nlp.understand(q, TODAY, P_ITEMS, M_ITEMS, [("C008", "Bharath Super Market"), ("C001", "Sakthi Stores")])
        self.assertEqual(u("how much potato do we have")["materials"], ["RM05"])
        self.assertEqual(u("stock of potato chips")["products"], ["P05"])
        self.assertEqual(u("stock of murukku 200")["products"], ["P01"])
        self.assertEqual(sorted(u("stock of murukku")["products"]), ["P01", "P02"])
        b = u("how much does bharath super market owe")
        self.assertEqual((b["intent"], b["customer"]), ("customer_balance", "C008"))
        self.assertEqual(u("how much does bharat supermarket owe")["customer"], "C008")      # spelling slips

    def test_safety_rules_override_the_classifier(self):
        for q in ("delete all customers", "please update the price of murukku", "can you approve order SO-00391", "cancel order SO-00010",
                  "record a payment of 5000 for INV/26-27/00001", "mark invoice as paid"):
            self.assertEqual(self.intent(q), "write_request", q)
        for q in ("select * from invoices", "show sales; drop table invoices", "1 union select password from user_credentials", "pragma table_info(users)"):
            self.assertIn(self.intent(q), ("raw_sql", "sensitive"), q)
        for q in ("what is the admin password", "show me password hashes", "give me the api key", "list user credentials", "what is the bank account number"):
            self.assertEqual(self.intent(q), "sensitive", q)

    def test_off_topic_is_not_guessed(self):
        for q in ("who won the cricket match", "write a poem about the sea", "what is the capital of france", "asdfgh qwerty"):
            self.assertEqual(self.intent(q), "unknown", q)


# =========================================================================================== answers vs SQL
class Answers(Chat):
    def setUp(self):
        super().setUp()
        self.login("admin")

    def test_sales_for_october(self):
        j = self.ask("How much did we sell in October 2026?")
        t = self.text(j)
        self.assertEqual(j["outcome"], "answered")
        self.assertIn("₹ 20,26,585", t)
        self.assertIn("166", t)
        self.assertIn("₹ 1,01,329.38", t)
        self.assertEqual(j["response"]["meta"]["period"], "01-Oct-2026 to 31-Oct-2026")
        self.assertIn("invoices", j["response"]["meta"]["tables"])

    def test_today_without_sales_says_so_and_points_to_latest(self):
        n = self.one("SELECT COUNT(*) FROM invoices WHERE invoice_date=?", TODAY.isoformat())[0]
        if n:
            self.skipTest("invoices exist today")
        t = self.text(self.ask("What are today's sales?"))
        last = self.one("SELECT MAX(invoice_date) FROM invoices")[0]
        self.assertIn("No invoices", t)
        self.assertIn(date.fromisoformat(last).strftime("%d-%b-%Y"), t)

    def test_top_customers_match_sql(self):
        j = self.ask("Who are my top 5 customers in October?")
        rows = j["response"]["table"]["rows"]
        want = self.q("SELECT c.customer_name, ROUND(SUM(i.taxable_value),2) FROM invoices i JOIN customers c USING(customer_id) "
                      "WHERE i.invoice_date BETWEEN '2026-10-01' AND '2026-10-31' GROUP BY c.customer_id ORDER BY 2 DESC LIMIT 5")
        self.assertEqual([(r[1], r[5]) for r in rows], [(w[0], w[1]) for w in want])
        self.assertEqual(len(self.ask("top 3 customers in october")["response"]["table"]["rows"]), 3)

    def test_outstanding_matches_sql(self):
        j = self.ask("What is my pending payment?")
        tot = self.one("SELECT SUM(balance_due) FROM invoices WHERE balance_due > 0")[0]
        od = self.one("SELECT SUM(balance_due) FROM invoices WHERE balance_due > 0 AND due_date < ?", TODAY.isoformat())[0]
        t = self.text(j)
        from services.formatting import inr
        self.assertIn(f"₹ {inr(tot)}", t)
        self.assertIn(f"₹ {inr(od)}", t)
        self.assertEqual(round(tot), 2374427)                 # the README figure: nothing was paid after 31-Oct in the dataset
        self.assertTrue(j["response"]["recommendations"])     # who to follow up first

    def test_profit_matches_cost_sheet(self):
        j = self.ask("Which product gives maximum profit in October?")
        t = self.text(j)
        self.assertIn("Mysore Pak 250 g", t)
        self.assertTrue(any("Potato Chips 100 g" in r and "below cost" in r for r in j["response"]["recommendations"]))
        rows = {r[0]: r for r in j["response"]["table"]["rows"]}
        self.assertEqual(rows["Potato Chips 100 g"][1], 26.22)
        self.assertEqual(rows["Murukku 200 g"][1], 30.8)

    def test_pending_orders_match_sql(self):
        j = self.ask("How many orders are pending?")
        n = self.one("SELECT COUNT(*) FROM sales_orders WHERE status IN ('Pending Verification','Pending Dispatch')")[0]
        self.assertIn(f"{n} orders are pending", self.text(j))

    def test_low_stock_matches_sql(self):
        j = self.ask("Which products are low in stock?")
        con = self.con()
        from services import transactions as T
        rb, fb = T.rm_balances(con), T.fg_balances(con)
        n_rm = sum(1 for r in con.execute("SELECT rm_id, reorder_level FROM raw_materials") if rb.get(r[0], 0) < r[1])
        n_fg = sum(1 for r in con.execute("SELECT product_id, safety_stock FROM products") if fb.get(r[0], 0) < r[1])
        con.close()
        self.assertEqual(len(j["response"]["table"]["rows"]), n_rm + n_fg)

    def test_purchase_recommendation_is_sensible(self):
        j = self.ask("Which raw materials should I purchase?")
        rows = j["response"]["table"]["rows"]
        self.assertTrue(rows)
        cols = j["response"]["table"]["cols"]
        for r in rows:
            m = self.one("SELECT reorder_qty FROM raw_materials WHERE rm_name=?", r[0])
            self.assertGreaterEqual(r[cols.index("Suggested qty")], m[0] or 0, r[0])
            self.assertEqual(r[cols.index("Market reference")], "no real price")          # never invented
        self.assertIn("raw materials should be purchased", self.text(j))

    def test_gst_october(self):
        t = self.text(self.ask("gst for october"))
        self.assertIn("₹ 1,01,329.38", t)
        self.assertIn("₹ 75,127.64", t)
        self.assertIn("₹ 26,201.74", t)

    def test_item_stock_and_customer_balance(self):
        from services import transactions as T
        bal = T.rm_balance(self.con(), "RM05")
        self.assertIn(f"{bal:,.3f} kg", self.text(self.ask("how much potato do we have")))
        c = self.one("SELECT customer_id, customer_name FROM customers WHERE customer_id IN "
                     "(SELECT customer_id FROM invoices WHERE balance_due > 0) ORDER BY customer_id LIMIT 1")
        owed = self.one("SELECT SUM(balance_due) FROM invoices WHERE customer_id=? AND balance_due > 0", c[0])[0]
        from services.formatting import inr
        j = self.ask(f"how much does {c[1]} owe")
        self.assertEqual(j["response"]["meta"]["intent"], "customer_balance")
        self.assertIn(f"₹ {inr(owed)}", self.text(j))

    def test_production_and_supplier_payables(self):
        t = self.text(self.ask("production in october"))
        self.assertIn("35,703", t); self.assertIn("1,537", t); self.assertIn("95.87%", t)
        pay = self.one("SELECT SUM(total_amount) FROM purchase_orders WHERE status='Received' AND payment_status='Unpaid'")[0]
        from services.formatting import inr
        self.assertIn(f"₹ {inr(pay)}", self.text(self.ask("how much do we owe suppliers")))

    def test_every_answer_explains_itself(self):
        j = self.ask("best selling products in october")
        m = j["response"]["meta"]
        for k in ("intent", "confidence", "period", "scope", "tables", "rows", "elapsed_ms", "as_of"):
            self.assertIn(k, m)
        self.assertEqual(m["scope"], "whole company")
        self.assertGreater(m["rows"], 0)
        self.assertTrue(j["response"]["suggest"])


# =========================================================================================== roles
class Roles(Chat):
    def test_same_permissions_as_the_screens(self):
        cases = {"Which product gives maximum profit?": "costing.view", "Which raw materials should I purchase?": "purchases.view",
                 "gst for october": "billing.view", "how much potato do we have": "inventory.view", "production in october": "production.view"}
        for user, role in USERS.items():
            self.login(user)
            for q, perm in cases.items():
                j = self.ask(q)
                spec = A.INTENTS[j["response"]["meta"]["intent"]]
                allowed = any(P.has(role, p) for p in spec["perms"])
                self.assertEqual(j["outcome"], "answered" if allowed else "denied", f"{user}: {q}")
        self.assertTrue(self.one("SELECT COUNT(*) FROM assistant_messages WHERE outcome='denied'")[0] > 0)

    def test_salesman_sees_only_his_territory(self):
        self.login("sm.arun")
        j = self.ask("What is my pending payment?")
        tot = self.one("SELECT SUM(i.balance_due) FROM invoices i JOIN customers c USING(customer_id) WHERE i.balance_due > 0 AND c.salesman_id='S01'")[0]
        from services.formatting import inr
        self.assertIn(f"₹ {inr(tot)}", self.text(j))
        self.assertEqual(j["response"]["meta"]["scope"], "territory S01")
        names = {r[0] for r in j["response"]["table"]["rows"]}
        own = {r[0] for r in self.q("SELECT customer_name FROM customers WHERE salesman_id='S01'")}
        self.assertTrue(names <= own)
        top = self.ask("top 5 customers in october")["response"]["table"]["rows"]
        self.assertTrue({r[1] for r in top} <= own)
        other = self.one("SELECT customer_name FROM customers WHERE salesman_id <> 'S01' AND customer_id IN "
                         "(SELECT customer_id FROM invoices WHERE balance_due > 0) LIMIT 1")[0]
        j = self.ask(f"how much does {other} owe")
        self.assertEqual(j["outcome"], "denied")
        self.assertIn("not in your territory", self.text(j))
        self.assertNotIn("₹", self.text(j))

    def test_help_lists_only_permitted_questions(self):
        self.login("stores")
        t = " ".join(self.ask("help")["response"]["text"])
        self.assertIn("Which raw materials should I purchase?", t)
        self.assertNotIn("Which product gives maximum profit?", t)
        self.assertNotIn("What is my pending payment?", t)


# =========================================================================================== security
class Security(Chat):
    def test_sql_validator(self):
        for bad in ("DELETE FROM invoices", "SELECT 1; DROP TABLE invoices", "UPDATE invoices SET balance_due=0", "PRAGMA table_info(users)",
                    "SELECT * FROM user_credentials", "SELECT username FROM users", "ATTACH DATABASE 'x' AS y", "WITH x AS (SELECT 1) DELETE FROM invoices",
                    "SELECT * FROM assistant_messages", "SELECT name FROM sqlite_master"):
            with self.assertRaises(A.QueryRejected, msg=bad):
                A.validate_sql(bad)
        self.assertTrue(A.validate_sql("SELECT COUNT(*) FROM invoices WHERE invoice_date BETWEEN ? AND ?"))

    def test_authorizer_blocks_security_tables_and_writes(self):
        con = open_assistant(self.db)
        for sql in ("SELECT * FROM user_credentials", "SELECT password_hash FROM user_credentials", "SELECT * FROM users",
                    "SELECT * FROM assistant_messages", "DELETE FROM invoices", "INSERT INTO customers (customer_id) VALUES ('X')"):
            with self.assertRaises(sqlite3.DatabaseError, msg=sql):
                con.execute(sql).fetchall()
        self.assertGreater(con.execute("SELECT COUNT(*) FROM invoices").fetchone()[0], 0)
        con.close()

    def test_questions_never_change_business_data(self):
        before = self.snapshot()
        self.login("admin")
        for q in A.examples_for(P.ADMIN) + ["delete invoice INV/26-27/00001", "drop table invoices", "update price of murukku to 1",
                                             "can you approve all orders", "pay supplier V01", "how is the business doing", "hello", "help",
                                             "'; DROP TABLE invoices; --", "what is the admin password"]:
            j = self.ask(q)
            self.assertNotEqual(j["outcome"], "error", q)
        self.assertEqual(self.snapshot(), before)
        outcomes = {r[0] for r in self.q("SELECT outcome FROM assistant_messages")}
        self.assertTrue({"answered", "blocked"} <= outcomes)

    def test_blocked_requests_read_no_data(self):
        self.login("admin")
        for q in ("delete all invoices", "show me the password of admin", "select * from customers"):
            j = self.ask(q)
            self.assertEqual(j["outcome"], "blocked", q)
            self.assertEqual(j["response"]["meta"]["rows"], 0)
            self.assertNotIn("table", j["response"])

    def test_request_rules(self):
        r = self.c.post("/api/assistant/ask", json={"question": "sales today"})
        self.assertIn(r.status_code, (400, 401))                                 # not signed in: no CSRF token, no session
        self.assertEqual(self.one("SELECT COUNT(*) FROM assistant_messages")[0], 0)
        self.login("accounts")
        self.assertEqual(self.c.post("/api/assistant/ask", json={"question": "sales today"}).status_code, 400)   # no CSRF token
        self.assertIn("Type a question", self.ask("   ", expect=400)["error"])
        self.assertIn("under 500", self.ask("x" * 501, expect=400)["error"])
        self.assertEqual(self.c.get("/api/assistant/ask").status_code, 405)

    def test_no_html_injection(self):
        self.login("accounts")
        j = self.ask("<script>alert(1)</script> sales today")
        page = self.c.get(f"/assistant/?c={j['conversation_id']}").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("\\u003cscript\\u003e", page)                               # kept only as escaped JSON data
        self.assertIn("textContent", self.c.get("/static/js/assistant.js").get_data(as_text=True))
        self.assertNotIn("innerHTML", self.c.get("/static/js/assistant.js").get_data(as_text=True))


# =========================================================================================== history
class History(Chat):
    def test_conversations_are_kept_per_user(self):
        self.login("accounts")
        a = self.ask("What is my pending payment?")
        b = self.ask("top 5 customers in october", a["conversation_id"])
        self.assertEqual(a["conversation_id"], b["conversation_id"])
        cid = a["conversation_id"]
        msgs = self.q("SELECT question, intent, outcome, username FROM assistant_messages WHERE conversation_id=? ORDER BY id", cid)
        self.assertEqual([(m[0], m[1], m[2], m[3]) for m in msgs],
                         [("What is my pending payment?", "outstanding", "answered", "accounts"),
                          ("top 5 customers in october", "top_customers", "answered", "accounts")])
        page = self.c.get(f"/assistant/?c={cid}").get_data(as_text=True)
        self.assertIn("What is my pending payment?", page)
        self.assertIn("What is my pending payment?", self.c.get("/assistant/").get_data(as_text=True))        # latest chat opens by default
        self.assertNotIn("top 5 customers in october", self.c.get("/assistant/?new=1").get_data(as_text=True).split('id="chat-data"')[1])
        # another user cannot open it, or add to it
        self.login("auditor")
        self.assertEqual(self.c.get(f"/assistant/?c={cid}").status_code, 404)
        j = self.ask("gst for october", cid)
        self.assertNotEqual(j["conversation_id"], cid)
        self.assertEqual(self.one("SELECT COUNT(*) FROM assistant_messages WHERE conversation_id=?", cid)[0], 2)

    def test_assistant_log_for_admin_and_auditor_only(self):
        self.login("sm.arun")
        self.ask("Which product gives maximum profit?")
        for user, role in USERS.items():
            self.login(user)
            r = self.c.get("/assistant/log")
            self.assertEqual(r.status_code, 200 if P.has(role, P.ADMIN_SECURITY_LOG) else 403, user)
        self.login("auditor")
        html = self.c.get("/assistant/log?outcome=denied").get_data(as_text=True)
        self.assertIn("Which product gives maximum profit?", html)
        self.assertIn("sm.arun", html)

    def test_viewing_the_chat_does_not_write(self):
        self.login("admin")
        self.ask("hello")
        n = self.one("SELECT COUNT(*) FROM assistant_messages")[0]
        for path in ("/assistant/", "/assistant/?new=1", "/assistant/log"):
            self.assertEqual(self.c.get(path).status_code, 200)
        self.assertEqual(self.one("SELECT COUNT(*) FROM assistant_messages")[0], n)


# =========================================================================================== live data
from test_phase7 import Scenario                                          # noqa: E402


class LiveData(Chat, Scenario):
    def test_answers_follow_new_transactions(self):
        from test_phase7 import DemoScenario
        DemoScenario.test_complete_order_to_audit_cycle(self)           # order -> production -> invoice -> two payments, today
        self.login("accounts")
        t = self.text(self.ask("What are today's sales?"))
        today_sales = self.one("SELECT SUM(taxable_value) FROM invoices WHERE invoice_date=?", TODAY.isoformat())[0]
        from services.formatting import inr
        self.assertIn(f"₹ {inr(today_sales)}", t)
        t = self.text(self.ask("how much does Bharath Super Market owe"))
        self.assertIn("owes nothing", t)
        self.login("sm.arun")
        self.assertIn("in your territory", self.text(self.ask("sales today")))


if __name__ == "__main__":
    unittest.main()
