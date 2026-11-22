"""Phase 6 verification: audit & reports.

* Every report is checked against the reference figures in README.md (October 2026).
* Report, export, audit-pack, invoice-PDF and stock-count access is checked for every role.
* Excel exports carry live SUM formulas; when LibreOffice and the xlsx recalc script are available they are
  recalculated and must show no errors and the same totals. PDFs must be valid.
* Stock-count adjustments: recorded first, posted only on approval, once, by someone other than the counter,
  and the stock ledgers stay consistent.
Run from the project folder:   python -m unittest discover -s tests -v
"""
import io, json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from openpyxl import load_workbook                                      # noqa: E402
from services import permissions as P, reports as R, transactions as T  # noqa: E402
from test_phase23 import USERS                                          # noqa: E402
from test_phase4 import Base                                            # noqa: E402

OCT = dict(start="2026-10-01", end="2026-10-31")
RECALC = os.environ.get("OTA_RECALC_SCRIPT") or "/root/.claude/skills/synced/d2bdac38-88e7-42c6-87c3-b2403a1320b1_55e8084c-b65f-4356-8d7f-a36721062a06/xlsx/scripts/recalc.py"
CAN_RECALC = os.path.exists(RECALC) and shutil.which("soffice") is not None


def col(res, name):
    return res["cols"].index(name)


def total(res, name):
    return res["totals"][col(res, name)]


class ReferenceFigures(Base):
    """README.md 'Reference figures (October 2026)' - the reports must reproduce them exactly."""

    def run_report(self, key, **p):
        con = self.con()
        params = dict(start=OCT["start"], end=OCT["end"], month="2026-10", asof="2026-10-31") | p
        try:
            return R.run(con, key, params)
        finally:
            con.close()

    def test_october_production_yield_and_wastage(self):
        r = self.run_report("production_yield")
        self.assertEqual(len(r["rows"]), 186)
        self.assertEqual(total(r, "Expected"), 37240)
        self.assertEqual(total(r, "Actual"), 35703)
        self.assertEqual(total(r, "Wastage pkts"), 1537)
        self.assertEqual(round(total(r, "Wastage kg"), 1), 326.4)
        self.assertEqual(round(total(r, "Material cost Rs")), 1196317)
        self.assertEqual(sum(1 for x in r["rows"] if x[col(r, "Flag")] == "LOW YIELD"), 12)
        all_time = self.run_report("production_yield", start="2026-01-01", end="2026-12-31")
        self.assertEqual(sum(1 for x in all_time["rows"] if x[col(r, "Flag")] == "LOW YIELD"), 18)
        by_product = self.run_report("wastage_by_product")
        self.assertEqual((total(by_product, "Actual"), total(by_product, "Wastage pkts"), total(by_product, "Low-yield batches")), (35703, 1537, 12))

    def test_bom_standard_vs_actual(self):
        r = self.run_report("bom_variance")
        self.assertEqual(round(total(r, "Excess cost Rs")), 20481)
        for x in r["rows"]:
            self.assertAlmostEqual(x[col(r, "Actual qty")] - x[col(r, "Standard qty")], x[col(r, "Variance qty")], places=2)
        self.assertIsNone(total(r, "Standard qty"))                       # kg + pcs + litre are never added together

    def test_gst_collected_and_input_gst(self):
        g = self.run_report("gst_summary")
        self.assertEqual(len(g["rows"]), 1)
        self.assertEqual(total(g, "Sales taxable Rs"), 2026585.40)
        self.assertEqual((total(g, "CGST"), total(g, "SGST"), total(g, "IGST")), (36222.92, 36222.92, 28883.54))
        self.assertEqual(total(g, "Output GST"), 101329.38)
        self.assertEqual(total(g, "Input GST (ITC)"), 75127.64)
        self.assertEqual(total(g, "Net GST payable"), round(101329.38 - 75127.64, 2))
        reg = self.run_report("sales_register")
        self.assertEqual((len(reg["rows"]), round(total(reg, "Invoice total Rs"))), (166, 2127916))
        hsn = self.run_report("hsn_summary")
        self.assertEqual(total(hsn, "Total tax"), 101329.38)

    def test_customer_outstanding_and_overdue(self):
        a = self.run_report("customer_ageing")
        self.assertEqual(round(total(a, "Total outstanding")), 2374427)
        overdue = sum(total(a, c) for c in ("1-30 days", "31-60 days", "61-90 days", "Over 90 days"))
        self.assertEqual(round(overdue), 723097)
        o = self.run_report("overdue_invoices")
        self.assertEqual(round(total(o, "Balance Rs")), 723097)
        self.assertTrue(all(x[col(o, "Days overdue")] >= 1 for x in o["rows"]))

    def test_cost_per_packet_and_margin(self):
        r = self.run_report("cost_sheet")
        cost = {x[0]: x[col(r, "Cost/pkt")] for x in r["rows"]}
        expected = {"Murukku 200 g": 30.80, "Murukku 500 g": 75.05, "Mixture 200 g": 40.86, "Mixture 500 g": 101.63, "Potato Chips 100 g": 26.22,
                     "Banana Chips 200 g": 40.61, "Mysore Pak 250 g": 83.97, "Besan Laddu 250 g": 69.22}
        self.assertEqual(cost, expected)
        losses = [x[0] for x in r["rows"] if x[col(r, "Margin/pkt")] < 0]
        self.assertEqual(losses, ["Potato Chips 100 g"])
        from services import costing as C
        con = self.con()
        self.assertEqual(round(C.cost_sheet(con, "2026-10")["totals"]["overhead"], 2), 390787.74)
        con.close()

    def test_orders_on_15_october(self):
        r = self.run_report("orders_by_day")
        day = {x[0]: x[col(r, "Orders")] for x in r["rows"]}
        self.assertEqual(day["2026-10-15"], 7)

    def test_audit_summary_matches_reports(self):
        con = self.con()
        s = R.audit_summary(con, OCT["start"], OCT["end"])
        con.close()
        self.assertEqual((s["output"], s["wastage"], s["low_yield"], s["invoices"]), (35703, 1537, 12, 166))
        self.assertEqual((s["output_gst"], s["input_gst"]), (101329.38, 75127.64))
        self.assertEqual((round(s["outstanding"]), round(s["overdue"]), round(s["net_variance"])), (2374427, 723097, 20481))
        self.assertEqual(s["loss_makers"], ["Potato Chips 100 g"])

    def test_purchase_vs_market_never_invents_a_reference(self):
        """The dataset has no real Agmarknet prices yet: every reference must be blank, not estimated."""
        r = self.run_report("purchase_vs_market")
        self.assertEqual(len(r["rows"]), 22)
        self.assertTrue(all(x[col(r, "Market reference")] is None and x[col(r, "Difference %")] is None for x in r["rows"]))

    def test_purchase_vs_market_uses_real_reference_within_7_days(self):
        con = self.con()
        po = con.execute("SELECT pi.rm_id, po.po_date, pi.rate FROM purchase_order_items pi JOIN purchase_orders po USING(po_no) "
                         "WHERE po.po_date BETWEEN '2026-10-01' AND '2026-10-31' ORDER BY po.po_date LIMIT 1").fetchone()
        con.execute("INSERT INTO rm_reference_prices (computed_at, rm_id, status, match_type, source, price_date, ref_rate_per_uom, uom) "
                    "VALUES ('2026-11-01 10:00:00', ?, 'AVAILABLE', 'EXACT', 'Agmarknet test', date(?, '-3 day'), 40.0, 'kg')", (po["rm_id"], po["po_date"]))
        con.commit(); con.close()
        r = self.run_report("purchase_vs_market")
        hit = [x for x in r["rows"] if x[col(r, "Market reference")] is not None]
        self.assertTrue(hit)
        self.assertEqual(hit[0][col(r, "Market reference")], 40.0)
        self.assertEqual(hit[0][col(r, "Difference %")], round((po["rate"] - 40) * 100 / 40, 1))


class ReportAccess(Base):
    def test_report_screens_per_role(self):
        inv = self.one("SELECT invoice_no FROM invoices LIMIT 1")[0]
        for user, role in USERS.items():
            self.login(user)
            idx = self.c.get("/reports/")
            self.assertEqual(idx.status_code, 200 if P.has(role, "reports.view") else 403, user)
            for key, rep in R.REPORTS.items():
                ok = P.has(role, "reports.view") and R.allowed(role, rep)
                self.assertEqual(self.c.get(f"/reports/{key}").status_code, 200 if ok else 403, f"{user} {key}")
                if idx.status_code == 200:
                    listed = f'/reports/{key}"' in idx.get_data(as_text=True)
                    self.assertEqual(listed, ok, f"{user} listing {key}")
            self.assertEqual(self.c.get("/reports/gst_summary/export.csv").status_code,
                             200 if P.has(role, "reports.view") and P.has(role, "billing.view") else 403, user)
            pack_ok = P.has(role, "audit.view")
            self.assertEqual(self.c.get("/audit/").status_code, 200 if pack_ok else 403, user)
            self.assertEqual(self.c.get("/audit/pack/2026-10.pdf").status_code, 200 if pack_ok else 403, user)
            self.assertEqual(self.c.get(f"/billing/pdf/{inv}").status_code, 200 if P.has(role, "billing.view") else 403, user)
            self.assertEqual(self.c.get("/inventory/count").status_code, 200 if P.has(role, "inventory.edit") else 403, user)
        # audit reports are open to every role that can open the Audit page
        for key in ("bom_variance", "production_yield", "rm_stock_variance", "purchase_vs_market", "cost_sheet"):
            self.assertTrue(R.allowed(P.ACCOUNTANT, R.REPORTS[key]), key)
        self.assertFalse(R.allowed(P.SALESMAN, R.REPORTS["gst_summary"]))
        # who may approve adjustments
        self.assertEqual({u for u, r in USERS.items() if P.has(r, P.AUDIT_APPROVE)}, {"admin", "accounts"})
        self.assertEqual({u for u, r in USERS.items() if P.has(r, "audit.view")}, {"admin", "accounts", "auditor"})

    def test_bad_parameters(self):
        self.login("admin")
        self.assertEqual(self.c.get("/reports/no_such_report").status_code, 404)
        self.assertEqual(self.c.get("/reports/gst_summary/export.exe").status_code, 404)
        self.assertEqual(self.c.get("/audit/pack/1999-01.xlsx").status_code, 404)
        self.assertEqual(self.c.get("/audit/pack/2026-10.csv").status_code, 404)
        self.assertEqual(self.c.get("/billing/pdf/INV-NOPE").status_code, 404)
        r = self.c.get("/reports/sales_register?start=not-a-date&end=2026-13-45")      # falls back to the latest month
        self.assertEqual(r.status_code, 200)
        self.assertIn("2026-10-01 to 2026-10-31", r.get_data(as_text=True))
        r = self.c.get("/reports/sales_register?start=2026-10-31&end=2026-10-01")      # reversed range is swapped
        self.assertIn("2026-10-01 to 2026-10-31", r.get_data(as_text=True))
        self.assertEqual(self.c.get("/reports/cost_sheet?month=2026-99").status_code, 200)
        self.assertEqual(self.c.get("/audit/?month=garbage").status_code, 200)

    def test_report_screen_shows_reference_figures(self):
        self.login("accounts")
        html = self.c.get("/reports/gst_summary?start=2026-10-01&end=2026-10-31").get_data(as_text=True)
        for fig in ("20,26,585.40", "36,222.92", "28,883.54", "1,01,329.38", "75,127.64"):
            self.assertIn(fig, html)
        html = self.c.get("/audit/?month=2026-10").get_data(as_text=True)
        for fig in ("23,74,427", "7,23,097", "35,703", "1,537", "20,481", "Potato Chips 100 g"):
            self.assertIn(fig, html)


class Exports(Base):
    def setUp(self):
        super().setUp()
        self.login("auditor")

    def xlsx(self, path):
        r = self.c.get(path)
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheetml", r.headers["Content-Type"])
        self.assertIn("attachment", r.headers["Content-Disposition"])
        f = os.path.join(self.tmp, "x.xlsx")
        with open(f, "wb") as fh:
            fh.write(r.data)
        return f

    def recalc(self, f):
        out = subprocess.run([sys.executable, RECALC, f, "90"], capture_output=True, text=True, timeout=180)
        res = json.loads(out.stdout)
        self.assertEqual(res.get("status"), "success", res)
        self.assertEqual(res.get("total_errors", 0), 0, res)
        return load_workbook(f, data_only=True)

    def test_report_excel_has_sum_formula_totals(self):
        f = self.xlsx("/reports/gst_summary/export.xlsx?start=2026-10-01&end=2026-10-31")
        ws = load_workbook(f).active
        self.assertEqual(ws["A1"].value, "GST summary - output vs input")
        hdr = [c.value for c in ws[5]]
        total_row = 7                                           # header row 5, one month on row 6, total on row 7
        self.assertEqual(ws.cell(total_row, 1).value, "Total")
        c = hdr.index("Output GST") + 1
        self.assertTrue(str(ws.cell(total_row, c).value).startswith("=SUM("))
        self.assertEqual(ws.cell(6, c).value, 101329.38)
        self.assertEqual(ws.cell(6, 1).font.name, "Arial")

    @unittest.skipUnless(CAN_RECALC, "LibreOffice / recalc.py not available")
    def test_audit_pack_excel_recalculates_without_errors(self):
        f = self.xlsx("/audit/pack/2026-10.xlsx")
        wb = self.recalc(f)
        self.assertEqual(wb.sheetnames[0], "Summary")
        self.assertGreaterEqual(len(wb.sheetnames), len(R.PACK) + 1)
        summary = {r[0]: r[1] for r in wb["Summary"].iter_rows(min_row=6, values_only=True) if r[0]}
        self.assertAlmostEqual(summary["Output GST collected (CGST+SGST+IGST)"], 101329.38, places=2)
        self.assertAlmostEqual(summary["Input GST on purchases (ITC eligible)"], 75127.64, places=2)
        self.assertEqual(round(summary["Customer outstanding at month end"]), 2374427)
        self.assertEqual(round(summary["Overdue at month end"]), 723097)
        self.assertEqual(summary["Packets produced"], 35703)
        self.assertEqual(summary["Wastage packets"], 1537)
        self.assertEqual(round(summary["Material used above BOM standard - net (Rs)"]), 20481)

    @unittest.skipUnless(CAN_RECALC, "LibreOffice / recalc.py not available")
    def test_every_report_excel_recalculates(self):
        self.login("admin")
        for key in R.REPORTS:
            f = self.xlsx(f"/reports/{key}/export.xlsx?start=2026-10-01&end=2026-10-31&month=2026-10&asof=2026-10-31")
            self.recalc(f)

    def test_pdfs_are_valid(self):
        for path in ("/reports/production_yield/export.pdf?start=2026-10-01&end=2026-10-31", "/audit/pack/2026-10.pdf",
                     "/reports/cost_sheet/export.pdf?month=2026-10"):
            r = self.c.get(path)
            self.assertEqual(r.status_code, 200, path)
            self.assertEqual(r.headers["Content-Type"], "application/pdf")
            self.assertTrue(r.data.startswith(b"%PDF"), path)
            self.assertIn(b"%%EOF", r.data[-1024:])
        pack = self.c.get("/audit/pack/2026-10.pdf").data
        self.assertGreater(pack.count(b"/Type /Page\n") + pack.count(b"/Type /Page "), 10)

    def test_csv_has_header_rows_and_total(self):
        r = self.c.get("/reports/overdue_invoices/export.csv?asof=2026-10-31")
        self.assertEqual(r.status_code, 200)
        text = r.data.decode("utf-8-sig").splitlines()
        self.assertEqual(text[0], "Overdue invoices")
        self.assertTrue(text[3].startswith("Invoice,Date,Customer"))
        self.assertTrue(text[-1].startswith("Total"))
        self.assertIn("723097", text[-1].replace(".0", ""))

    def test_tax_invoice_pdf_intra_and_inter_state(self):
        self.login("accounts")
        for supply in ("Intra-State", "Inter-State"):
            inv = self.one("SELECT invoice_no FROM invoices WHERE " + ("igst > 0" if supply == "Inter-State" else "igst = 0") + " LIMIT 1")[0]
            r = self.c.get(f"/billing/pdf/{inv}")
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.data.startswith(b"%PDF"))
            self.assertIn(inv.replace("/", "-") + ".pdf", r.headers["Content-Disposition"])
        html = self.c.get(f"/billing/invoice/{inv}").get_data(as_text=True)
        self.assertIn("/billing/pdf/", html)

    def test_exports_do_not_write(self):
        before = self.one("SELECT (SELECT COUNT(*) FROM app_audit_trail) + (SELECT COUNT(*) FROM raw_material_stock_ledger)")[0]
        self.login("admin")
        for key in R.REPORTS:
            for fmt in ("csv", "xlsx", "pdf"):
                self.assertEqual(self.c.get(f"/reports/{key}/export.{fmt}").status_code, 200, f"{key}.{fmt}")
        self.assertEqual(self.one("SELECT (SELECT COUNT(*) FROM app_audit_trail) + (SELECT COUNT(*) FROM raw_material_stock_ledger)")[0], before)


class StockAdjustments(Base):
    def rm_bal(self, rm):
        return self.one("SELECT balance_qty FROM raw_material_stock_ledger WHERE rm_id=? ORDER BY id DESC LIMIT 1", rm)[0]

    def fg_bal(self, p):
        return self.one("SELECT balance_qty FROM finished_goods_stock_ledger WHERE product_id=? ORDER BY id DESC LIMIT 1", p)[0]

    def test_count_then_approve_posts_once(self):
        self.login("stores")
        bal = self.rm_bal("RM01")
        ledger_rows = self.one("SELECT COUNT(*) FROM raw_material_stock_ledger")[0]
        r = self.post("/inventory/count", {"type": "rm", "qty_RM01": round(bal - 2.5, 3), "reason_RM01": "Spillage / handling loss",
                                           "qty_RM02": self.rm_bal("RM02")}, follow=True)
        self.assertIn("2 item(s), 1 difference(s)", r.get_data(as_text=True))
        rows = self.q("SELECT * FROM monthly_stock_audit WHERE counted_by='stores' ORDER BY id")
        self.assertEqual([(x["item_id"], x["difference"]) for x in rows], [("RM01", -2.5), ("RM02", 0)])
        self.assertEqual(self.one("SELECT COUNT(*) FROM raw_material_stock_ledger")[0], ledger_rows)     # nothing posted yet
        cid = rows[0]["id"]
        self.assertEqual(self.post(f"/audit/adjustments/{cid}").status_code, 403)                        # store keeper cannot approve
        self.login("auditor")
        self.assertEqual(self.post(f"/audit/adjustments/{cid}").status_code, 403)                        # read-only role
        self.login("accounts")
        html = self.c.get("/reports/rm_stock_variance?start=2026-01-01&end=2030-12-31").get_data(as_text=True)
        self.assertIn("NOT POSTED", html)
        r = self.post(f"/audit/adjustments/{cid}", follow=True)
        self.assertIn("ADJ-0001", r.get_data(as_text=True))
        self.assertAlmostEqual(self.rm_bal("RM01"), round(bal - 2.5, 3), places=3)
        led = self.one("SELECT * FROM raw_material_stock_ledger ORDER BY id DESC LIMIT 1")
        self.assertEqual((led["txn_type"], led["reference_no"], led["qty_out"]), ("STOCK ADJUSTMENT", "ADJ-0001", 2.5))
        adj = self.one("SELECT * FROM stock_adjustments WHERE count_id=?", cid)
        self.assertEqual((adj["approved_by"], adj["counted_by"], adj["qty"]), ("accounts", "stores", -2.5))
        self.assertAlmostEqual(adj["value"], round(-2.5 * adj["rate"], 2), places=2)
        self.assertEqual(self.one("SELECT action FROM app_audit_trail WHERE reference_no='ADJ-0001'")[0], "STOCK_ADJUSTMENT_POSTED")
        # second approval refused, nothing more written
        r = self.post(f"/audit/adjustments/{cid}", follow=True)
        self.assertIn("already been posted", r.get_data(as_text=True))
        self.assertEqual(self.one("SELECT COUNT(*) FROM stock_adjustments")[0], 1)
        self.assertIn("ADJ-0001", self.c.get("/reports/rm_stock_variance?start=2026-01-01&end=2030-12-31").get_data(as_text=True))
        self.ledgers_consistent()

    def test_counter_cannot_approve_own_count(self):
        self.login("admin")
        bal = self.fg_bal("P01")
        self.post("/inventory/count", {"type": "fg", "qty_P01": bal - 1, "reason_P01": "Damaged / rat-bitten packets"})
        cid = self.one("SELECT id FROM monthly_stock_audit WHERE counted_by='admin'")[0]
        r = self.post(f"/audit/adjustments/{cid}", follow=True)
        self.assertIn("someone else must approve", r.get_data(as_text=True))
        self.assertEqual(self.fg_bal("P01"), bal)
        self.login("accounts")
        self.post(f"/audit/adjustments/{cid}")
        self.assertEqual(self.fg_bal("P01"), bal - 1)
        self.ledgers_consistent()

    def test_historical_count_difference_can_be_posted(self):
        """Differences already in monthly_stock_audit (from the dataset) are approved the same way."""
        a = self.one("SELECT * FROM monthly_stock_audit WHERE id=49")          # RM01, 31-Oct, -17.379
        self.assertEqual((a["item_id"], a["difference"]), ("RM01", -17.379))
        bal = self.rm_bal("RM01")
        self.login("accounts")
        self.post("/audit/adjustments/49")
        self.assertAlmostEqual(self.rm_bal("RM01"), round(bal - 17.379, 3), places=3)
        self.assertEqual(self.one("SELECT physical_qty FROM monthly_stock_audit WHERE id=49")[0], a["physical_qty"])   # count row untouched
        self.ledgers_consistent()

    def test_invalid_counts_write_nothing(self):
        self.login("stores")
        before = self.one("SELECT COUNT(*) FROM monthly_stock_audit")[0]
        bal = self.rm_bal("RM03")
        for form, msg in (({"type": "rm"}, "at least one item"),
                          ({"type": "rm", "qty_RM03": bal - 1}, "choose a reason"),
                          ({"type": "rm", "qty_RM03": -4, "reason_RM03": "Spillage / handling loss"}, "more than zero"),
                          ({"type": "rm", "qty_RM03": "abc"}, "must be a number"),
                          ({"type": "rm", "qty_RM03": bal, "count_date": "2099-01-01"}, "cannot be in the future")):
            r = self.post("/inventory/count", form, follow=True)
            self.assertIn(msg, r.get_data(as_text=True), form)
        self.assertEqual(self.one("SELECT COUNT(*) FROM monthly_stock_audit")[0], before)
        self.assertEqual(self.post("/inventory/count?type=xx", {"type": "xx"}).status_code, 404)

    def test_matched_count_has_nothing_to_post(self):
        self.login("stores")
        self.post("/inventory/count", {"type": "rm", "qty_RM04": self.rm_bal("RM04")})
        cid = self.one("SELECT id FROM monthly_stock_audit WHERE counted_by='stores'")[0]
        self.login("admin")
        r = self.post(f"/audit/adjustments/{cid}", follow=True)
        self.assertIn("nothing to post", r.get_data(as_text=True))
        self.assertEqual(self.one("SELECT COUNT(*) FROM stock_adjustments")[0], 0)

    def test_adjustment_cannot_make_stock_negative(self):
        """A shortage larger than the current balance is refused (stock has moved since the count)."""
        self.login("stores")
        bal = self.fg_bal("P02")
        if bal == 0:
            self.skipTest("P02 has no stock in this dataset copy")
        self.post("/inventory/count", {"type": "fg", "qty_P02": 0, "reason_P02": "Expired / spoiled"})
        cid = self.one("SELECT id FROM monthly_stock_audit WHERE counted_by='stores'")[0]
        # stock dispatched after the count, so the balance is now below the shortage
        c = self.con()
        c.execute("INSERT INTO finished_goods_stock_ledger (txn_date, product_id, txn_type, reference_no, qty_in, qty_out, balance_qty) "
                  "VALUES (date('now'), 'P02', 'DISPATCH', 'TEST', 0, ?, 0)", (bal,))
        c.commit(); c.close()
        self.login("accounts")
        r = self.post(f"/audit/adjustments/{cid}", follow=True)
        self.assertIn("would become negative", r.get_data(as_text=True))
        self.assertEqual(self.one("SELECT COUNT(*) FROM stock_adjustments")[0], 0)


if __name__ == "__main__":
    unittest.main()
