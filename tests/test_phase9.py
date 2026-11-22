"""Phase 9 - conversational intelligence and predictive analytics.

  Forecasting      weekly demand from the orders, four models, a hold-out test that never sees the test weeks,
                   80% ranges, accuracy reported against the naive baseline, gaps in the data treated as missing
  Inventory        BOM-based material use from the forecast, backlog first, run-out and order-by dates
  Separation       Verified facts / Predictions / Recommendations are kept apart in every forecast answer
  FollowUps        "what about yesterday?", "and for murukku?", "only Coimbatore customers", "and top customers?"
  TamilTanglish    questions in Tanglish and Tamil script reach the same answers as English; safety rules still apply
  Charts           chart data is consistent and safe to draw
  OptionalLLM      off by default; when on, any summary containing a number not in the verified answer is rejected
  Screens          Forecast screen and assistant controls, per role
"""
import hashlib, json, os, sqlite3, sys, unittest
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from services import forecast as F, lang, llm, nlp, permissions as P   # noqa: E402
from services.formatting import inr                                  # noqa: E402
from test_phase23 import USERS                                       # noqa: E402
from test_phase8 import Chat                                         # noqa: E402

TODAY = date.today()


class Forecasting(Chat):
    def test_weekly_demand_matches_the_orders(self):
        con = self.con()
        d = F.weekly_demand(con)
        self.assertEqual(d["start"], date(2026, 8, 1))
        self.assertEqual(len(d["weeks"]), 13)                                  # 1-Aug .. 30-Oct; the single day 31-Oct is not a complete week
        end = d["weeks"][-1][1].isoformat()
        for pid, series in d["series"].items():
            sql = self.one("SELECT COALESCE(SUM(i.qty_packets),0) FROM sales_order_items i JOIN sales_orders o USING(order_no) "
                           "WHERE o.status <> 'Cancelled' AND i.product_id=? AND o.order_date <= ?", pid, end)[0]
            self.assertEqual(sum(series), sql, pid)
        con.close()

    def test_models_on_known_series(self):
        line = [10, 20, 30, 40, 50, 60]
        self.assertEqual([round(v) for v in F.m_linear(line, 2)], [70, 80])
        self.assertEqual(F.m_naive(line, 2), [60.0, 60.0])
        self.assertEqual(F.m_ma4(line, 1), [45.0])
        self.assertEqual([round(v) for v in F.m_holt([50] * 10, 3)], [50, 50, 50])
        self.assertEqual(F.wape([100, 100], [90, 120]), 15.0)
        self.assertIsNone(F.wape([0, 0], [1, 1]))

    def test_holdout_never_sees_the_test_weeks(self):
        con = self.con()
        d = F.weekly_demand(con)
        con.close()
        y = d["series"]["P01"]
        a = F.product_forecast(y, d["weeks"])
        changed = y[:-4] + [v * 3 for v in y[-4:]]                             # change only the test weeks
        b = F.product_forecast(changed, d["weeks"])
        for k in F.MODELS:
            self.assertEqual(a["tested"][k]["pred"], b["tested"][k]["pred"], k)  # predictions identical -> no leakage
        self.assertNotEqual(a["tested"]["naive"]["wape"], b["tested"]["naive"]["wape"])

    def test_forecast_is_tested_and_has_ranges(self):
        con = self.con()
        fc = F.demand_forecast(con)
        con.close()
        for pid, f in fc["products"].items():
            self.assertTrue(f["ok"], pid)
            wapes = {k: v["wape"] for k, v in f["tested"].items()}
            self.assertEqual(f["model"], min(wapes, key=wapes.get))           # the best-tested model is the one used
            self.assertAlmostEqual(f["accuracy"], max(0, 100 - wapes[f["model"]]), places=1)
            self.assertLessEqual(f["wape"], f["naive_wape"])                  # never worse than repeating last week
            self.assertEqual(len(f["point"]), F.HORIZON)
            for lo, p, hi in zip(f["low"], f["point"], f["high"]):
                self.assertTrue(0 <= lo <= p <= hi, (pid, lo, p, hi))
            self.assertEqual(f["weeks"][0][0], date(2026, 10, 31))            # starts right after the last complete week
        t = fc["total"]
        self.assertTrue(0 < t["accuracy"] < 100)
        self.assertEqual(sum(t["point"]), sum(sum(f["point"]) for f in fc["products"].values()))

    def test_too_little_history_is_refused(self):
        f = F.product_forecast([5, 6, 7], [(date(2026, 1, 1), date(2026, 1, 7))] * 3)
        self.assertFalse(f["ok"])
        self.assertIn("at least", f["reason"])

    def test_a_gap_in_the_data_is_missing_not_zero(self):
        """An order entered today, after weeks with no data, must not turn the empty weeks into 'zero sales'."""
        self.login("sm.arun")
        self.create_order("C008", {"P05": 1})
        con = self.con()
        d = F.weekly_demand(con)
        con.close()
        self.assertEqual(len(d["weeks"]), 13)
        self.assertIn("treated as missing data, not as zero sales", d["gap_note"])

    def test_forecasting_reads_only(self):
        before = self.snapshot()
        con = self.con()
        F.inventory_forecast(con, TODAY)
        con.close()
        self.login("admin")
        self.assertEqual(self.c.get("/forecast/?product=P05").status_code, 200)
        self.assertEqual(self.snapshot(), before)


class Inventory(Chat):
    def test_material_use_follows_bom_and_forecast(self):
        con = self.con()
        inv = F.inventory_forecast(con, TODAY)
        fc = inv["forecast"]["products"]
        rows = {r["rm_id"]: r for r in inv["rows"]}
        exp = sum(fc[pid]["total"] * q / inv["horizon_days"] for pid, q in
                  con.execute("SELECT h.product_id, l.qty_per_packet FROM bom_lines l JOIN bom_header h ON h.bom_id=l.bom_id "
                              "WHERE h.is_active=1 AND l.rm_id='RM05'") if fc[pid]["ok"])
        self.assertAlmostEqual(rows["RM05"]["daily"], round(exp, 3), places=2)
        for r in inv["rows"]:
            free = r["stock"] + r["on_order"] - r["backlog_need"]
            self.assertEqual(r["status"] == "SHORT NOW", free <= 0.0005, r["rm_name"])
            if r["runout"]:
                self.assertGreaterEqual(r["order_by"], TODAY)
                self.assertLessEqual(r["order_by"], r["runout"])
            if r["days_worst"] is not None and r["days_best"] is not None:
                self.assertLessEqual(r["days_worst"], r["days_cover"] if r["days_cover"] is not None else 1e9)
                self.assertLessEqual(r["days_cover"], r["days_best"])
        con.close()

    def test_receiving_material_moves_the_run_out_date(self):
        con = self.con()
        before = {r["rm_id"]: r for r in F.inventory_forecast(con, TODAY)["rows"]}["RM05"]
        con.close()
        self.login("stores")
        r = self.post("/purchases/new", self.po_form("V03", {"RM05": (3000, 28.5)}))
        po = r.headers["Location"].rsplit("/", 1)[-1]
        self.post(f"/purchases/{po}", {"action": "receive", "supplier_invoice_no": "UVM/9001"})
        con = self.con()
        after = {r["rm_id"]: r for r in F.inventory_forecast(con, TODAY)["rows"]}["RM05"]
        con.close()
        self.assertAlmostEqual(after["stock"], before["stock"] + 3000, places=2)
        self.assertGreater(after["days_cover"], before["days_cover"])


class Separation(Chat):
    def setUp(self):
        super().setUp()
        self.login("accounts")

    def test_forecast_answer_has_three_separate_parts(self):
        j = self.ask("What will we sell in the next 4 weeks?")
        r = j["response"]
        self.assertEqual((j["outcome"], r["meta"]["intent"], r["kind"]), ("answered", "sales_forecast", "data"))
        con = self.con()
        fc = F.demand_forecast(con)
        con.close()
        total = sum(f["total"] for f in fc["products"].values())
        preds = " ".join(r["predictions"])
        facts = " ".join(r["text"])
        self.assertIn(f"{total:,}", preds.replace("**", ""))                        # the prediction is in Predictions ...
        self.assertNotIn(f"{total:,}", facts)                                         # ... and never among the facts
        self.assertIn(f"{fc['total']['accuracy']}% accurate", preds.replace("**", ""))
        self.assertIn("13 complete weeks", facts.replace("**", ""))
        self.assertTrue(r["recommendations"])
        self.assertIn("tested", r["meta"]["basis"])
        self.assertEqual(len(r["table"]["rows"]), 8)

    def test_ordinary_answers_have_no_predictions(self):
        r = self.ask("gst for october")["response"]
        self.assertEqual(r["predictions"], [])
        self.assertEqual(r["kind"], "data")
        r = self.ask("delete invoice INV/26-27/00001")["response"]
        self.assertEqual(r["kind"], "message")

    def test_inventory_prediction_for_one_material(self):
        r = self.ask("When will potato run out?")["response"]
        self.assertEqual(r["meta"]["intent"], "inventory_forecast")
        self.assertIn("Potato (raw)", " ".join(r["text"]))
        self.assertTrue(r["predictions"])
        self.assertTrue(any("Order" in x and "Potato" in x for x in r["recommendations"]))
        self.assertEqual([row[0] for row in r["table"]["rows"]], ["Potato (raw)"])

    def test_forecast_permissions(self):
        for user, role in USERS.items():
            self.login(user)
            for q in ("What will we sell next month?", "Which materials will run out soon?"):
                self.assertEqual(self.ask(q)["outcome"], "answered" if P.has(role, "forecast.view") else "denied", f"{user}: {q}")
            self.assertEqual(self.c.get("/forecast/").status_code, 200 if P.has(role, "forecast.view") else 403, user)


class FollowUps(Chat):
    def setUp(self):
        super().setUp()
        self.login("accounts")

    def chain(self, *qs):
        conv, out = None, []
        for q in qs:
            j = self.ask(q, conv)
            conv = j["conversation_id"]
            out.append(j)
        return out

    def test_sales_follow_ups(self):
        a, b, c, d, e = self.chain("What are the sales in October?", "what about September?", "and for murukku?",
                                   "only Coimbatore customers", "and top customers?")
        self.assertEqual(b["response"]["meta"]["intent"], "sales_summary")
        self.assertEqual(b["response"]["meta"]["period"], "01-Sep-2026 to 30-Sep-2026")
        self.assertEqual(b["response"]["meta"]["followup"], "same question, changed details")
        sep = self.one("SELECT SUM(taxable_value) FROM invoices WHERE invoice_date BETWEEN '2026-09-01' AND '2026-09-30'")[0]
        self.assertIn(f"₹ {inr(sep)}", self.text(b))
        mur = self.one("SELECT SUM(ii.taxable_value) FROM invoice_items ii JOIN invoices i USING(invoice_no) WHERE i.invoice_date BETWEEN "
                       "'2026-09-01' AND '2026-09-30' AND ii.product_id IN ('P01','P02')")[0]
        self.assertIn(f"₹ {inr(mur)}", self.text(c))
        cbe = self.one("SELECT SUM(ii.taxable_value) FROM invoice_items ii JOIN invoices i USING(invoice_no) JOIN customers cu USING(customer_id) "
                       "WHERE i.invoice_date BETWEEN '2026-09-01' AND '2026-09-30' AND ii.product_id IN ('P01','P02') AND cu.city='Coimbatore'")[0]
        self.assertIn(f"₹ {inr(cbe)}", self.text(d))
        self.assertIn("city Coimbatore", d["response"]["meta"]["scope"])
        self.assertEqual(e["response"]["meta"]["intent"], "top_customers")
        self.assertEqual(e["response"]["meta"]["followup"], "new question, same period and filters")
        self.assertTrue(all(r[2] == "Coimbatore" for r in e["response"]["table"]["rows"]))

    def test_follow_up_after_today_and_tanglish(self):
        a, b, c = self.chain("What are today's sales?", "what about yesterday?", "appo nethu?")
        self.assertEqual(b["response"]["meta"]["period"], (TODAY - timedelta(days=1)).strftime("%d-%b-%Y"))
        self.assertEqual(c["response"]["meta"]["intent"], "sales_summary")

    def test_a_new_full_question_starts_fresh(self):
        a, b = self.chain("sales in october for murukku", "which products are low in stock?")
        self.assertEqual(b["response"]["meta"]["intent"], "low_stock")
        self.assertIsNone(b["response"]["meta"]["followup"])

    def test_context_never_crosses_users_or_conversations(self):
        a = self.ask("sales in october")
        self.login("auditor")
        j = self.ask("and for murukku?", a["conversation_id"])
        self.assertNotEqual(j["conversation_id"], a["conversation_id"])
        self.assertIsNone(j["response"]["meta"]["followup"])
        self.login("accounts")
        j = self.ask("what about yesterday?")                                         # a new conversation: nothing to follow
        self.assertIsNone(j["response"]["meta"]["followup"])

    def test_salesman_follow_up_stays_in_territory(self):
        self.login("sm.arun")
        own_city = self.one("SELECT city FROM customers WHERE salesman_id='S01' AND customer_id IN (SELECT customer_id FROM invoices WHERE balance_due > 0) LIMIT 1")[0]
        other = self.one("SELECT city FROM customers WHERE city NOT IN (SELECT city FROM customers WHERE salesman_id='S01') LIMIT 1")[0]
        a, b, c = self.chain("What is my pending payment?", f"only {own_city}", f"only {other}")
        own = self.one("SELECT SUM(i.balance_due) FROM invoices i JOIN customers c USING(customer_id) WHERE i.balance_due > 0 "
                       "AND c.salesman_id='S01' AND c.city=?", own_city)[0]
        self.assertIn(f"₹ {inr(own)}", self.text(b))
        self.assertIn("territory S01", b["response"]["meta"]["scope"])
        self.assertEqual(c["outcome"], "denied")                                        # another salesman's city
        self.assertIn("not in your territory", self.text(c))
        self.assertNotIn("₹", self.text(c))


class TamilTanglish(Chat):
    CASES = [("indha maasam sales evlo?", "sales_summary"), ("nethu sales evvalavu", "sales_summary"), ("yaarukku payment pending?", "outstanding"),
             ("enna stock kammiya irukku?", "low_stock"), ("top 5 customers yaaru", "top_customers"), ("endha product la adhiga labam", "product_profit"),
             ("potato evlo irukku", "item_stock"), ("enna vaanganum", "purchase_recommendation"), ("orders evlo pending", "pending_orders"),
             ("adutha maasam sales evlo varum", "sales_forecast"), ("potato eppo theerum", "inventory_forecast"),
             ("இன்றைய விற்பனை எவ்வளவு?", "sales_summary"), ("எந்த பொருள் அதிக லாபம் தருகிறது?", "product_profit"),
             ("நிலுவை தொகை எவ்வளவு?", "outstanding"), ("குறைவான இருப்பு எது?", "low_stock"), ("அடுத்த மாதம் விற்பனை கணிப்பு", "sales_forecast"),
             ("உருளைக்கிழங்கு எப்போது தீரும்?", "inventory_forecast"), ("யாருக்கு பணம் நிலுவை?", "outstanding"), ("வணக்கம்", "greeting")]

    def test_intents(self):
        for q, want in self.CASES:
            self.assertEqual(nlp.understand(q, TODAY)["intent"], want, q)

    def test_language_detection_and_interpretation(self):
        t, l, ch = lang.normalise("indha maasam sales evlo?")
        self.assertEqual((t, l, ch), ("this month sales how much?", "tanglish", True))
        self.assertEqual(lang.normalise("இன்றைய விற்பனை எவ்வளவு?")[1], "tamil")
        self.assertEqual(lang.normalise("What are today's sales?")[1:], ("english", False))
        self.assertEqual(lang.normalise("sales more than last month")[0], "sales more than last month")   # English words untouched

    def test_same_answer_as_english(self):
        self.login("accounts")
        en = self.ask("What is my pending payment?")
        ta = self.ask("நிலுவை தொகை எவ்வளவு?")
        tg = self.ask("yaarukku payment pending?")
        self.assertEqual(en["response"]["text"], ta["response"]["text"])
        self.assertEqual(en["response"]["text"], tg["response"]["text"])
        self.assertEqual(ta["response"]["meta"]["language"], "tamil")
        self.assertTrue(ta["response"]["meta"]["interpreted"])
        self.assertEqual(tg["response"]["meta"]["language"], "tanglish")
        self.assertIsNone(en["response"]["meta"]["interpreted"])

    def test_safety_rules_in_tamil_and_tanglish(self):
        for q, want in (("invoice delete pannu", "write_request"), ("order cancel pannunga", "write_request"),
                        ("இந்த ஆர்டரை நீக்கு", "write_request"), ("admin கடவுச்சொல் என்ன", "sensitive")):
            self.assertEqual(nlp.understand(q, TODAY)["intent"], want, q)
        self.login("accounts")
        before = self.snapshot()
        self.assertEqual(self.ask("இந்த ஆர்டரை நீக்கு")["outcome"], "blocked")
        self.assertEqual(self.snapshot(), before)

    def test_unknown_tamil_words_are_dropped_not_guessed(self):
        u = nlp.understand("வானிலை எப்படி இருக்கிறது?", TODAY)              # "how is the weather?"
        self.assertEqual(u["intent"], "unknown")


class Charts(Chat):
    def test_chart_data_is_consistent(self):
        self.login("admin")
        seen = set()
        for q in ("sales in october", "top 5 customers in october", "What is my pending payment?", "Which product gives maximum profit in October?",
                  "best selling products in october", "production in october", "What will we sell in the next 4 weeks?",
                  "Which materials will run out soon?", "sales on 2026-10-15"):
            r = self.ask(q)["response"]
            ch = r.get("chart")
            self.assertTrue(ch, q)
            seen.add(ch["type"])
            for sr in ch["series"]:
                self.assertEqual(len(sr["values"]), len(ch["labels"]), q)
            if ch.get("band"):
                self.assertEqual(len(ch["band"]["low"]), len(ch["labels"]))
            json.dumps(ch)
        self.assertEqual(seen, {"bar", "hbar", "line"})

    def test_chart_script_is_safe(self):
        js = self.c.get("/static/js/minichart.js").get_data(as_text=True)
        self.assertIn("createElementNS", js)
        self.assertNotIn("innerHTML", js)
        self.assertNotIn("eval(", js)


class OptionalLLM(Chat):
    RESP = dict(text=["Sales for **October 2026**: **₹ 20,26,585** before GST from **166** invoices."],
                predictions=["Next 4 weeks: **52,558 packets** (range 22,262-83,196)."], recommendations=["Follow up with Malabar Traders."])

    def test_off_by_default(self):
        os.environ.pop("BIZORA_LLM", None)
        self.assertFalse(llm.enabled())
        self.assertIsNone(llm.summarise("q", self.RESP))
        self.login("accounts")
        self.assertNotIn("ai_summary", self.ask("sales in october")["response"])

    def test_summary_with_only_verified_numbers_is_accepted(self):
        sent = {}

        def fake(body):
            sent.update(body)
            return {"content": [{"type": "text", "text": "October sales were ₹20,26,585 from 166 invoices; the forecast is 52,558 packets."}]}
        out = llm.summarise("sales in october", self.RESP, transport=fake)
        self.assertEqual(out["text"][:14], "October sales ")
        self.assertIn("ANSWER", sent["messages"][0]["content"])
        self.assertIn("ONLY", sent["system"])

    def test_invented_numbers_are_rejected(self):
        fake = lambda body: {"content": [{"type": "text", "text": "Sales were ₹21,00,000 and will grow 12% next month."}]}
        out = llm.summarise("sales in october", self.RESP, transport=fake)
        self.assertIn("rejected", out)
        self.assertIn("21,00,000", out["rejected"])

    def test_failures_fall_back_quietly(self):
        def broken(body):
            raise OSError("no internet")
        self.assertIn("not reachable", llm.summarise("q", self.RESP, transport=broken)["rejected"])


class Screens(Chat):
    def test_forecast_screen(self):
        self.login("prod.mgr")
        html = self.c.get("/forecast/").get_data(as_text=True)
        for s in ("Tested accuracy", "How it was tested", "Material outlook", "WAPE", "80% range", "Repeat last week"):
            self.assertIn(s, html)
        self.assertEqual(self.c.get("/forecast/?product=P05").status_code, 200)
        self.assertEqual(self.c.get("/forecast/?product=NOPE").status_code, 404)

    def test_assistant_page_has_voice_and_examples(self):
        self.login("accounts")
        html = self.c.get("/assistant/?new=1").get_data(as_text=True)
        self.assertIn('id="mic"', html)
        self.assertIn("ta-IN", html)
        self.assertIn("Google", html)                                                 # the privacy note on the voice button
        self.assertIn("minichart.js", html)
        js = self.c.get("/static/js/assistant.js").get_data(as_text=True)
        for s in ("SpeechRecognition", "Verified facts", "Prediction", "Recommendations"):
            self.assertIn(s, js)


if __name__ == "__main__":
    unittest.main()
