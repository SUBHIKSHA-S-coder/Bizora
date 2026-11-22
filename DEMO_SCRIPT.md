# Demo video script: section 5 benchmark in 8 minutes

The nine steps run in order, as the problem statement asks. The mobile salesman view and the desktop admin view both appear. Target length is **7:30**, which leaves 30 seconds of slack under the 8-minute limit.

## Before recording
1. Start from clean benchmark data:
   * PowerShell: `Remove-Item instance\bizora_benchmark.db -ErrorAction Ignore; $env:HOST="0.0.0.0"; python wsgi.py`
   * Docker: `docker compose down -v; docker compose up --build`
2. **Desktop:** Chrome window at 1366×768 or larger, zoom 100%. Use a separate Chrome profile or an incognito window for each role you switch to, so the logins do not log each other out.
3. **Mobile:** either a real phone on the same Wi-Fi (`http://<PC IP>:5000`), or Chrome DevTools device mode set to *iPhone 12 Pro* (390 px). A real phone is more convincing for offline: switch on aeroplane mode.
4. Keep `benchmark_results.md` open in a tab for the closing shot.
5. Record at 1080p. Speak over each step: say the expected number, then point at it.

## Timeline

| Time | Who / view | Do | Point at |
|---|---|---|---|
| **0:00–0:25** | slide or README | "BIZORA: one entry at the source, flowing into stock, production, costing and accounts. Flask + SQLite, PWA for the salesman. All 11 benchmark checks pass." | the two-loop picture in the README |
| **0:25–0:45** | `supervisor`, desktop | **Inventory** | opening stock: flour 100, oil 30, spice 5, pouches 500, cartons 30, Murukku 50 |
| **0:45–1:25** | `supervisor` | **Step 1.** Purchases → New: supplier V01, Flour 60 kg @ 45 → *Create purchase order* → enter supplier invoice no. → *Goods received - post GRN* | flour ledger: +60, balance 160, source `PO-0001`; average rate now 43.125 |
| **1:25–2:05** | `supervisor` | **Step 2.** Production → *Plan* 1 batch of Murukku 200 g → open the run → enter flour 40 kg, oil 10.5 L, spice **1200 g**, pouches and cartons left blank ("issued at output") → *Issue materials* | the spice was entered in grams and converted to 1.2 kg; flour now 120, oil 19.5 |
| **2:05–2:50** | `supervisor` | **Step 3.** Good packets 188, damaged pouches 6, cartons used 9 → *Complete batch* | banner "Variance beyond 3% tolerance: Cooking oil, Yield"; oil **+5.0% FLAGGED**; yield **−6.0% FLAGGED**; pouches 194 issued, so the balance is **306**; Finished goods **238**; "9 cartons + 8 loose" |
| **2:50–3:40** | `salesman.a`, **mobile** | **Step 4.** Log in → New order → Retailer A → switch the unit to *packets* → 150 → *Send order*. Optional (+20 s): turn on aeroplane mode first. The order is "saved on this phone"; turn the network back on and it shows "Sent 1 order(s) saved while offline: SO-00001". | under a minute on a phone; the status tracker "Order created → Verified by admin …" |
| **3:40–4:35** | `admin`, desktop | **Step 5.** Sales Orders → SO-00001 | *Items & stock check*: in stock 238, free 238; *GST if invoiced now*: CGST + SGST |
| | | *Verify order* → GST Billing & Dispatch → vehicle no. → *Invoice & dispatch* → open the invoice | **₹7,500 + 187.50 + 187.50 = ₹7,875**; GSTIN, HSN 2106, `INV/26-27/00001`; *Download PDF*; *Share on WhatsApp* (signed 7-day link); Finished goods **88** |
| **4:35–5:25** | `salesman.b`, mobile → `admin` | **Step 6.** Distributor B, 120 packets, send. Admin opens SO-00002. | "**shortage of 32 packets**"; GST preview **IGST ₹300** (Karnataka); *Verify order* works, but the order stays "Stock ready: Waiting" and dispatch is refused. Production → plan shows net need 32 → **1 batch** suggested. |
| **5:25–5:45** | `admin` | **Step 7.** Payments → INV/26-27/00001 → 4000 → *Save* | Retailer A outstanding **₹3,875**, status Partially Paid |
| **5:45–6:25** | `supervisor` | **Step 8.** Run PB-00001 → overhead Labour 1200 → *Add*; Power/Gas 600 → *Add* | Run costing: materials 3,435 + packaging 620 + overheads 1,800 = 5,855 ÷ 188 = **₹31.14**; margin ₹18.86. Say: "moving weighted average, flour 43.125; FIFO would give 30.90; run overheads are charged to the run" |
| **6:25–7:15** | `auditor`, desktop | **Step 9.** Reports, filtered to this month | Stock summary (Check column all OK); Stock ledger (every row names PO / run / invoice); Production report (planned vs actual, FLAGGED); GSTR-1 B2B and GSTR-3B; Sales register; Customer ageing. *Export Excel* on one, *PDF* on another; Audit → *Audit pack (Excel)*. |
| **7:15–7:30** | `owner`, phone or desktop | Dashboard | Owner summary: today's orders, FG 88, variance alerts (oil +5%, yield −6%), cost per packet 31.14, dues 3,875 |
| **7:30–7:45** | terminal | `python run_benchmark.py` already run | "ALL 11 CHECKS PASS", and the same checks in `tests/test_benchmark.py` |

## If a step goes wrong while recording
* A typing mistake on an order: as admin, *Save correction* (it is logged), or *Reject* with a reason the salesman sees.
* A wrong invoice: *Issue credit note* (`CN/26-27/0001`). An invoice is never deleted.
* Anything else: stop, delete `instance/bizora_benchmark.db`, restart and record again. The seed rebuilds the same data every time.

## Lines worth saying (problem statement keywords)
* "Every stock balance comes from the ledger; the stock summary rebuilds opening + receipts − issues ± adjustments = closing."
* "Packaging is issued when output is recorded, so damaged pouches are counted, not guessed."
* "Money is calculated in Decimal and rounded per tax line; invoices restart numbering each financial year."
* "Each role sees only its own screens: the salesman only his territory, the auditor and owner cannot change anything."
