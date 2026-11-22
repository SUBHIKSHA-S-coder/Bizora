# BIZORA – Smart Manufacturing Management System

*Intelligent Manufacturing & Business Management* (formerly the Order-to-Audit Management System), Phases 2 to 9.

* **Phase 2:** web application, secure sign-in, role-based access.
* **Phase 3:** ERP layout and a live dashboard built from real SQL.
* **Phase 4:** business transactions: customers and suppliers, products and BOM, sales orders, purchase orders and GRN, production, stock ledgers, GST invoice and dispatch, payments.
* **Phase 5:** costing (cost per packet, overheads, margins); real Agmarknet market prices with source and date; genuine supplier invoice rates; the simulated live feed connected to the app.
* **Phase 6:** Audit page (the eight audit checks), 22 reports with Excel / PDF / CSV export, a monthly audit pack, physical stock counts with approved adjustments, and a PDF tax invoice.
* **Phase 9:** conversational intelligence and predictive analytics. Follow-up questions; Tamil and Tanglish questions; charts in answers; tested sales forecasts with ranges; BOM-based material run-out prediction; a Forecasts screen; optional voice input; an optional LLM summary (off by default). Every forecast answer keeps **Verified facts**, **Predictions** and **Recommendations** apart.
* **Phase 8:** BIZORA rebranding and the **AI Business Assistant**: plain-English questions answered from the BIZORA database, within each role's permissions.
* **Phase 7:** final end-to-end testing (every role, order-to-invoice, production-to-inventory, partial payments, shortages and adjustments), separate online tests for real market prices, a command to export every report, and the demonstration (`DEMO_SCRIPT.md` and a captioned walkthrough video in `demo/`).

## Run (Windows, VS Code terminal)
```bat
cd order_to_audit
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
python app.py
```
Then open **http://127.0.0.1:5000**. Optional: run `python live_feed.py` in a second terminal for simulated live events. `python reset_database.py` restores the original data; the current file is saved to `backups/` first.

## Demo accounts (password `Demo@2026`)
| Username | Role | Can do |
|---|---|---|
| `admin` | Admin | Everything: masters (customers, suppliers, product prices), verify or cancel orders, users |
| `sm.arun`, `sm.bala`, `sm.karthik`, `sm.dinesh` | Salesman | Create orders for **own territory** customers; cancel own orders before verification |
| `prod.mgr` | Production Manager | Plan batches, record output and wastage, cancel planned batches |
| `stores` | Store Keeper | Issue BOM materials, raise purchase orders, post goods received (GRN), **enter physical stock counts** |
| `accounts` | Accountant | GST invoice and dispatch, delivery confirmation, customer receipts, supplier payments, **approve stock-count adjustments** |
| `auditor` | Auditor (read-only) | Sees every screen and report, the audit pack, the transaction trail and the security log; changes nothing |

## Phase 5: costing, market prices, live feed
| Screen | Who | What it shows |
|---|---|---|
| **Costing** | Admin, Accountant, Production Manager, Auditor | Monthly cost sheet per product: actual material cost from batches, standard against actual material, cost of wastage, overhead shared by kg produced, total cost per packet, margin at the list rate, realised rate and gross margin on sales, and cost per packet over the months. The Accountant and Admin record expenses. A month with no overhead recorded is **flagged, not estimated**. |
| **Market Prices** | Admin, Accountant (change); Production, Stores, Auditor (view) | **Real** Agmarknet prices: fetch with your `DATA_GOV_IN_API_KEY`, or upload a CSV downloaded from agmarknet.gov.in. Each material shows its cost basis (**ACTUAL_INVOICE → MARKET_REFERENCE → MISSING**) with price date, age, source and match type, plus a price history chart. The ledger average is shown separately because it includes the simulated dataset. Genuine supplier invoice rates need an invoice number and a document reference. The Admin edits the ingredient ↔ commodity mapping. |
| **Live Feed** | all roles except Salesman | `live_feed.py` events with running, stopped or not-started status, always marked **SIMULATED**. The dashboard shows the same status, and feed events in its activity list carry a *simulated* tag. |

To fetch real prices, set the key in the same terminal before starting the app:
```bat
set DATA_GOV_IN_API_KEY=your-key
python app.py
```
The key is read only from the environment; it is never stored in the project or the database.

## Phase 9: conversational intelligence and predictive analytics
**Three kinds of statement, always kept apart in an answer**

| Section | What it contains | Where it comes from |
|---|---|---|
| **Verified facts** (green) | Figures read from the database: sales, stock, balances, history | Read-only SQL on the ledgers and documents |
| **Prediction** (orange, dashed) | Forecasts, always with an 80% range and the accuracy measured in a test | The forecasting models, tested before use |
| **Recommendations** (blue) | Suggested actions: what to order and by when, who to follow up, what to plan | Rules applied to the facts and predictions. The decision stays with the user |

**Sales forecasting (`services/forecast.py`, Forecasts screen, or ask *What will we sell in the next 4 weeks?*)**
* **Demand** = packets ordered per product per complete week (cancelled orders excluded). The dataset gives 13 weeks: 01-Aug to 30-Oct-2026. A gap of more than 2 weeks with no orders is treated as *missing data*, not as zero sales.
* **Four models:** naive (repeat last week), 4-week moving average, linear trend, and Holt's exponential smoothing.
* **Test before use:** each model is trained on the first 9 weeks and predicts the last 4 weeks (03-Oct to 30-Oct). Error is measured as WAPE, and accuracy = 100% − WAPE. The best-tested model is used for each product, and its accuracy is reported next to the naive baseline. A test makes sure the models never see the test weeks.
* **Result on this dataset:** 62.2% overall; by product, from 42% (Mixture 500 g) to 79% (Murukku 200 g). October contains a demand spike that 13 weeks of history cannot predict. BIZORA shows this accuracy and a wide range instead of hiding it. Because the model is chosen on the same test weeks, real accuracy may be a little lower.
* **Forecast:** the next 4 weeks after the last complete week, with an 80% range (± 1.28 × the test RMSE, widening with the horizon, never below zero).

**Inventory prediction (ask *Which materials will run out soon?* or *When will potato run out?*)**
* Material use per day = forecast packets × BOM quantity per packet.
* Material already needed for verified orders (the production plan) is taken off stock + open purchase orders first.
* This gives days of cover (with a range), a run-out date, an order-by date (run-out − supplier lead time) and a suggested quantity.

**Conversations**
* **Follow-ups:**
  - *What are today's sales?* → *what about yesterday?* → *and for murukku?* → *only Coimbatore customers* → *and top customers?*
  - Each follow-up keeps the period, products and city it didn't change.
  - Context is kept per conversation and never shared between users.
  - A salesman naming a city outside his territory is refused.
* **Tamil and Tanglish:**
  - *indha maasam sales evlo?*, *yaarukku payment pending?*, *potato eppo theerum*, *இன்றைய விற்பனை எவ்வளவு?*, *உருளைக்கிழங்கு எப்போது தீரும்?*
  - Questions are rewritten word by word with the lists in `services/lang.py`, and the rewritten question is shown under *How I answered*. Unknown Tamil words are dropped, never guessed.
  - Answers are in English. Safety rules work in all three languages: *invoice delete pannu* and *இந்த ஆர்டரை நீக்கு* are refused.
* **Charts in answers:** small SVG bar, horizontal bar and line charts (`static/js/minichart.js`). They need no library and work offline.
* **Voice input (optional):** a microphone button with English or Tamil (ta-IN). It appears only in browsers with speech recognition (Chrome, Edge). Chrome sends the audio to Google's speech service; BIZORA receives only the text.
* **LLM summary (optional, off by default):** set `BIZORA_LLM=anthropic` and `ANTHROPIC_API_KEY`, and optionally `BIZORA_LLM_MODEL` (default `claude-haiku-5-5`).
  - The model only rewrites the verified answer into 2–3 sentences.
  - Its text is rejected if it contains any number that is not in the verified answer.
  - When it is on, answer text is sent to the provider. Without a key or internet, nothing changes.

## Phase 8: BIZORA AI Business Assistant
Open **AI Assistant** in the sidebar (every role has it) and type a question, or click one of the suggested questions.

| Ask, for example | You get |
|---|---|
| What are today's sales? | Sales and invoice count for today. If there are none, the latest day with sales. Comparison with the previous period. Sales by product |
| Which products are low in stock? | Finished goods below safety stock and raw materials below reorder level, with what to plan or buy |
| Who are my top 5 customers? | Ranking for the month (or the period you name), each customer's share, and concentration risk |
| What is my pending payment? | Outstanding and overdue amounts, ageing buckets, the customers to follow up first |
| Which product gives maximum profit? | The cost sheet: cost per packet, margin per packet and %, profit on what was sold, and products sold below cost |
| How many orders are pending? | Orders waiting for verification or dispatch, how many can be invoiced now, the oldest order |
| Which raw materials should I purchase? | Quantity to buy (production plan + reorder level - stock - already on order), supplier, last rate, estimated value, real market reference |
| More | GST for a month, production and wastage, stock of a named item, one customer's balance, supplier payables, a business overview, *help* |

**How it works**
```text
question → NLP (intent classifier + period / top-N / product / material / customer extraction)
        → safety rules (write requests, raw SQL, passwords: refused before any data is read)
        → permission check (same role matrix as the screens; salesmen limited to their territory)
        → business query engine (fixed, parameterised SELECT templates, each validated before it runs)
        → read-only SQLite connection with an authorizer (security tables unreadable, writes impossible)
        → data processing → answer + table + recommendations + links + follow-up questions
        → chat history and audit log (assistant_conversations, assistant_messages)
```
* **NLP runs locally.** A multinomial Naive Bayes classifier is trained when the app starts, on example questions in `services/nlp.py`. It uses words, word pairs and character 3-grams, so paraphrases and typos ("outstandng amount", "potato chps stock") still work. Off-topic or uncertain questions get "I'm not sure", never a guess. It needs no internet, API key or extra package.
* **Every answer can be checked:** *How I answered* shows the intent understood and its confidence, the period, the scope, the tables read, the rows read, and the time taken.
* **Read-only, by design.** "Delete invoice…", "approve all orders" and "select * from users" are refused and logged. Changes go through the screens and their business rules.
* **Chat history** is kept per user; nobody else can open your conversations. The **Assistant Log** (Admin, Auditor) lists every question with its user, intent, outcome and rows read.

## Phase 7: final testing and demonstration
```bat
python -m unittest discover -s tests -v              REM 133 offline tests - no internet or API key needed
set DATA_GOV_IN_API_KEY=your-key
python -m unittest discover -s tests_online -v       REM real Agmarknet prices (skipped without a key)
python export_reports.py --month 2026-10             REM every report + audit pack -> exports\2026-10\ (Excel and PDF)
```
| Plan item | Where it is tested or delivered |
|---|---|
| Test all user roles | `tests/test_phase7.py` **AllRoles**: each role tries 10 key actions; allowed ones succeed and the rest get 403. Every role's sidebar works and no placeholder pages remain. Every screen for every role is also covered in `test_phase23.py` and `test_phase4.py`. |
| Order-to-invoice workflow | **DemoScenario**: the 11 demo steps through the real screens, from the salesman's order to the auditor's review, including the invoice PDF and the user trail for each step |
| Production-to-inventory workflow | **DemoScenario** steps 3–7: BOM requirement → issue (12.6 L oil against 12 L) → output and wastage → finished stock +590 → the variance shown to the auditor |
| Partial payments | **PartialPayments**: three part payments (UPI, cash, cheque), over-payment and a missing UTR refused, receipts and overdue reports follow the balance, exact settlement |
| Stock shortages and audit adjustments | **ShortageAndAdjust**: a count finds 50 kg potato → approved adjustment → material issue refused ("Raise a purchase order first") → PO + GRN → issue succeeds. A finished-goods shortage keeps an order waiting. A finished-goods count adjustment reduces sellable stock. |
| Market price fetching, separate from offline tests | `tests_online/test_market_online.py` calls the real data.gov.in API: records parse, prices are dated and carry their source, there are no duplicates on re-fetch, unmapped ingredients stay MISSING, and the project database is never touched. Without a key these tests are skipped, never passed. |
| Export reports to Excel and PDF | `export_reports.py` (68 files with `--csv`) plus the screens. **AfterTheCycle** checks the GST and stock totals still agree after new transactions, and that October's reference figures are unchanged. |
| Record a 3–5 minute demonstration | `DEMO_SCRIPT.md`: what to click and what to say, with timings. `demo/order_to_audit_demo.mp4`: the same scenario as a 4:20 captioned walkthrough recorded from the app |

## Phase 6: audit and reports
| Screen | Who | What it does |
|---|---|---|
| **Audit** (`/audit/`) | Admin, Accountant, Auditor | One month on one page: (1) BOM standard vs actual material, (2) yield and wastage, (3) raw material and (4) finished goods stock variance, (5) purchase rate vs real market reference, (6) cost per packet and margin, (7) output GST vs input GST, (8) customer outstanding and overdue. Count differences waiting for approval are listed with **Approve & post**. **Audit pack** downloads the whole month as one Excel workbook (summary sheet + 19 report sheets) or one PDF. |
| **Reports** (`/reports/`) | Admin, Accountant, Auditor, Production Manager, Store Keeper — each sees only reports on data their role may view | 22 reports in 8 groups. Pick a date range, month or "as on" date; view on screen; export to **Excel** (live `SUM` totals, Arial, frozen headers, filters), **PDF** (A4 landscape, page numbers) or **CSV**. |
| **Inventory → Physical stock count** | Store Keeper, Admin | Enter shelf counts; the system balance is read at the moment of saving and a reason is required for any difference. **Stock does not change here.** |
| **GST Billing → invoice → Download PDF** | roles that can view billing | A4 tax invoice with GSTIN, HSN, CGST/SGST or IGST, round-off and amount in words. |

**Adjustment rules.** A difference is posted to the stock ledger (`STOCK ADJUSTMENT`, reference `ADJ-nnnn`, dated the day of approval) only when an Accountant or Admin approves it; the person who counted cannot approve their own count; each count line can be posted once; stock can never go negative. Raw materials are valued at weighted-average cost, finished goods at average material cost per packet. Approved postings are kept in the new table `stock_adjustments`; the count rows themselves are never changed.

**Honesty rules carried into the reports.** *Purchase vs market* shows a reference only when a real Agmarknet price exists within 7 days before the order; otherwise it is blank, never estimated. Quantities in different units (kg, litre, pcs) are never added together. A month without recorded overhead is flagged on the cost sheet and in the audit pack.

### Reports checked against the reference figures (October 2026)
| Reference figure | Report | Result |
|---|---|---|
| 186 batches, 37,240 expected, **35,703** produced, **1,537** wastage packets (326.4 kg), material ₹11,96,317 | Production batches – yield & wastage | equal |
| 12 low-yield batches in October (18 in all) | Production batches (flag LOW YIELD) | equal |
| Material above BOM **₹20,481** | BOM standard vs actual | equal |
| Taxable ₹20,26,585.40 · CGST 36,222.92 · SGST 36,222.92 · IGST 28,883.54 · **output GST ₹1,01,329.38** | GST summary, HSN summary, Sales register (166 invoices, ₹21,27,916) | equal |
| **Input GST ₹75,127.64** | GST summary | equal |
| Outstanding at 31-Oct **₹23,74,427**, overdue **₹7,23,097** | Customer ageing, Overdue invoices | equal |
| Cost per packet P01 30.80 … P08 69.22; Potato Chips 100 g below cost | Cost sheet | equal |
| 7 orders on 15-Oct | Orders received by day | equal |

## Demonstration: the full cycle
| # | Sign in as | Screen | Action |
|---|---|---|---|
| 1 | `sm.arun` | Sales Orders → New order | A Coimbatore customer, 20 cartons of Potato Chips 100 g. Status becomes *Pending Verification*. |
| 2 | `admin` | the order | Check the stock and credit panels, then **Verify order**. Stock is reserved and the production plan updates. |
| 3 | `prod.mgr` | Production | The plan suggests batches. Plan 2 batches. |
| 4 | `stores` | Production → batch | **Issue materials**: enter actual quantities (try 12.6 L oil against the BOM's 12). Raw material stock drops. |
| 5 | `prod.mgr` | Production → batch | **Complete batch**: 290 good packets, reason "Sealing rejects". Yield 96.67%; finished stock rises. |
| 6 | `accounts` | GST Billing & Dispatch | The order is under *Ready to invoice*. Enter the vehicle and click **Invoice & dispatch**. CGST/SGST are calculated, finished stock falls, and the printable tax invoice opens. |
| 7 | `accounts` | Payments | Record a part payment (UPI with a UTR), then the balance. The invoice moves Unpaid → Partially Paid → Paid. |
| 8 | `stores` | Purchases | Raise a PO from the reorder list, then **post the GRN** with the supplier's invoice number. Stock rises at the purchase rate. |
| 9 | `accounts` | Purchases → PO | **Record supplier payment**. |
| 10 | `auditor` | Transaction Trail / Inventory → ledger | Every step with user, time and before/after values. Each stock movement is in the ledgers. |
| 11 | `accounts` | Costing | October: Potato Chips costs ₹ 26.22 against a ₹ 25 selling rate (a loss maker). Record an expense and watch the cost per packet change. |
| 12 | `accounts` | Market Prices | Fetch (or upload) real Agmarknet prices. Potato and banana get dated market rates; packing materials stay MISSING. Record a genuine invoice rate and see it take priority. |
| 13 | `admin` | Live Feed / Dashboard | Run `python live_feed.py` in a second terminal. Events arrive live, marked simulated. |
| 14 | `stores` | Inventory → Physical stock count | Count Rice Flour 2.5 kg below the system balance, reason "Spillage / handling loss". Stock is unchanged. |
| 15 | `accounts` | Audit | October figures match the table above. Under *Count differences waiting for approval*, **Approve & post** the new count: ADJ-0001 appears and Rice Flour stock falls by 2.5 kg. |
| 16 | `accounts` | Audit → Audit pack (Excel / PDF) | Download the October pack. The Summary sheet's GST, production and outstanding figures are formulas linked to the report sheets. |
| 17 | `auditor` | Reports | Open any report, change the period, export to Excel, PDF or CSV. The auditor can view and download but cannot approve. |

## How Phase 4 protects the data
- **One place for writes:** every business write goes through `services/transactions.py`. Each action runs in one locked transaction: all affected tables are updated together, or nothing is saved if a rule fails.
- **Rules enforced on the server, for example:**
  - Customer GSTIN must match the state code.
  - Salesmen can order only for their own territory.
  - Material issue cannot exceed stock or be more than 25% above the BOM.
  - Output cannot exceed the BOM, and a wastage reason is needed when output is lower.
  - Only verified orders that are fully in stock can be invoiced.
  - A receipt cannot exceed the balance due, and non-cash receipts need a reference.
  - A PO can be received and paid only once.
- **Existing tables keep their structure.** Workflow state is in `production_workflow`, the user trail in `app_audit_trail` and approved stock adjustments in `stock_adjustments`; all three are new tables.
- **Viewing never writes.** Pages read through a read-only connection. A test opens every screen as every role and confirms no table changes.
- **Safe with the live feed.** `live_feed.py` now re-reads stock from the database and locks it before each event, so the app and the feed never overwrite each other.
- **Backup:** `backups/order_to_audit_original.db` stays byte-identical to the original.

## Tests: 197 offline + 6 online
| File | Tests | Covers |
|---|---|---|
| `tests/test_live_prices.py` | 8 | Original offline tests, unchanged |
| `tests/test_phase23.py` | 44 | Sign-in, sessions, CSRF, lockout, hashes, every route × role, dashboard figures, database preservation (updated for the new routes and tables) |
| `tests/test_phase4.py` | 28 | Each module's rules and roles; rollback on errors; GST (intra- and inter-state, distributor discount); weighted-average cost; ledgers consistent; no duplicate numbers; viewing never writes; app and live feed together |
| `tests/test_phase5.py` | 17 | October cost sheet equals the README; standard and wastage cost from SQL; expenses change overhead, with validation and roles; months without overhead flagged; Agmarknet fetch, CSV upload, no-key message; invoice beats market beats missing; nothing ever invented; mapping changes; live feed status and simulated labels |
| `tests/test_phase6.py` | 25 | Every reference figure above; report, export, audit-pack, invoice-PDF and stock-count access for every role; Excel totals are formulas and (where LibreOffice is installed) recalculate with no errors; PDFs valid; CSV totals; stock count → approve → ledger, once only, never by the counter, never negative; invalid counts save nothing; exports never write |
| `tests/test_phase7.py` | 11 | End-to-end demo scenario, shortage → adjustment → purchase → production, partial payments, all roles × key actions, reports and exports after the cycle, `export_reports.py` |
| `tests/test_phase8.py` | 33 | BIZORA branding on every screen and document. NLP: the 7 example questions, 50 unseen paraphrases (98% correct), periods, names, safety rules, off-topic questions. Every answer figure checked against direct SQL. Role permissions and territory. SQL validator and authorizer. Asking never changes business data. CSRF, sign-in and input limits. No HTML injection. Per-user history. Assistant log. Answers follow new transactions |
| `tests/test_phase9.py` | 31 | Weekly demand equals the orders. Models on known series. **Hold-out never sees the test weeks** (changing them doesn't change the predictions). Best model chosen; never worse than naive; ranges valid. Too little history refused; a data gap is missing, not zero. Forecasting writes nothing. Material use = forecast × BOM; status, run-out and order-by rules; receiving stock moves the run-out date. Facts, predictions and recommendations kept apart. Forecast permissions per role. Follow-ups checked against SQL (period, product, city, topic change, no leaking between users or conversations, territory). 19 Tamil and Tanglish questions; same answers as English; safety rules in Tamil. Chart data consistent and safe. LLM off by default; invented numbers rejected; failures fall back. Forecast screen and voice controls |
| `tests_online/test_market_online.py` | 6 | Real Agmarknet API (needs `DATA_GOV_IN_API_KEY` and internet; run separately) |

---


# Order-to-Audit Management System: Sample Dataset

**Company:** Sri Annapoorna Snacks & Sweets (fictional), Coimbatore, Tamil Nadu
**Period:** 01-Aug-2026 to 31-Oct-2026 (3 complete months, ready for a monthly audit)
**Nature:** Synthetic data. It comes from a day-by-day simulation of the factory, so every table agrees with the others: an order becomes an invoice only when finished-goods stock is available, every production batch draws raw materials through the BOM, and every stock movement shows up in a ledger.

> All names, GSTINs, phone numbers and the FSSAI number are made up and are not real registrations.

## Files

| File | Use |
|---|---|
| `csv/*.csv` | One CSV per table (26 tables). Import these into MySQL, PostgreSQL, MongoDB and so on. |
| `order_to_audit.db` | A ready SQLite database with primary and foreign keys and every table loaded. |
| `schema.sql` | The CREATE TABLE statements, with PK/FK relationships. |
| `order_to_audit_dataset.xlsx` | All tables in one workbook, one sheet per table, for browsing. |
| `live_prices.py` | Real Agmarknet market reference prices linked to BOM costing (see below). |
| `generate_dataset.py` | The generator. Change the seed, dates, products or volumes, then run it again. |

## Live (real-time) data feed

`live_feed.py` picks up where the database ends and keeps writing new transactions with the current date and time. Each event follows the same business rules as the historical data, so stock, GST and outstanding balances stay correct while it runs.

```bash
# Terminal 1: start the feed (Python 3 standard library only; nothing to install)
python live_feed.py --backfill          # fill 1-Nov to yesterday, then add one live event every 5 s
python live_feed.py --interval 2        # live only, one event every 2 s

# Terminal 2: watch the numbers change
python live_dashboard.py
```

| Event | Tables written |
|---|---|
| ORDER_RECEIVED / ORDER_CANCELLED | sales_orders, sales_order_items |
| BATCH_COMPLETED (or MATERIAL_SHORTAGE) | production_batches, production_material_consumption, both stock ledgers |
| INVOICE_DISPATCHED | invoices, invoice_items, dispatches, finished_goods_stock_ledger, sales_orders.status |
| PAYMENT_RECEIVED | customer_payments, invoices.amount_paid / balance_due / payment_status |
| PURCHASE_ORDERED → GOODS_RECEIVED | purchase_orders, purchase_order_items, raw_material_stock_ledger |
| SUPPLIER_PAID | supplier_payments, purchase_orders.payment_status |

* The first run adds a `created_at` timestamp column to the transaction tables and creates an **`event_log`** table, which is the live activity feed for your dashboard or app. Your web app can poll `SELECT * FROM event_log WHERE id > :last_seen_id`.
* Live mode runs on compressed time so a demo stays busy: purchase orders arrive after `--grn-delay` seconds (default 120), and orders can be dispatched `--dispatch-delay` seconds after they arrive (default 60). Backfill uses realistic daily rules: 7 batches a day, supplier lead times in days, and payments after the due date.
* Options: `--db`, `--interval`, `--max-events`, `--backfill`, `--grn-delay`, `--dispatch-delay`, `--seed`.
* Keep a copy of the original `order_to_audit.db` if you want the reference answers below to stay valid. The feed adds records from November onwards and also marks some older invoices as paid.

## Real market reference prices (`live_prices.py`)

This script fetches **real** daily wholesale (mandi) prices from AGMARKNET through the Government of India open-data API (data.gov.in). It links them to the BOM raw materials and uses them in costing.

> **Important:** Agmarknet prices are *market reference* rates in Rs per quintal. They are **not** the price the factory actually paid. Genuine supplier invoice rates are kept separately in `actual_purchase_rates`. When an invoice rate exists, it always takes priority.

**Setup.** Keep the key on your own machine. Never put it in the code or in a chat.
```bash
export DATA_GOV_IN_API_KEY="your-key"            # Windows: setx DATA_GOV_IN_API_KEY "your-key", then open a new terminal
python live_prices.py --probe                    # 1. checks the API and shows the field names and 3 sample rows
python live_prices.py --list-commodities         # 2. lists the commodity names Tamil Nadu mandis actually report
python live_prices.py --fetch --export           # 3. fetches prices, updates costing, writes CSV + Excel to ./exports/
python live_prices.py --fetch --watch 3600       #    real-time mode: fetches again every hour
python live_prices.py --status                   #    shows which ingredients have a real price and the per-packet coverage
```
If `--probe` reports an error, data.gov.in may have moved the dataset to a new resource ID. Open the Agmarknet daily-price dataset on data.gov.in, copy the resource ID from its API tab, and pass `--resource-id <id>` or set `DATA_GOV_IN_RESOURCE_ID`. If the API is down, download a CSV from agmarknet.gov.in and load it with `--from-csv file.csv`; the script handles Agmarknet column headers.

**Cost basis rules (applied in `v_rm_cost_basis`)**

| Priority | Basis | Meaning |
|---|---|---|
| 1 | `ACTUAL_INVOICE` | A genuine supplier invoice rate, loaded with `--import-actuals invoices.csv` (see the template `actual_purchase_rates_template.csv`) |
| 2 | `MARKET_REFERENCE` | The median of the modal prices across Tamil Nadu markets on the latest reported date, converted from Rs/quintal to Rs/kg, with its date and source stored |
| 3 | `MISSING` | No valid source. The ingredient is left unpriced and is **never estimated** |

**How each ingredient is matched** (stored in `commodity_mapping`, which you can edit):

| Match | Ingredients | Notes |
|---|---|---|
| EXACT | Potato, Raw banana (Nendran preferred), Sugar, Ghee | Sugar and ghee are reported by only a few markets, so they are often MISSING |
| PROXY | Rice flour ← Rice, Besan ← Chana dal, Fried gram ← Chana dal, Peanuts ← Groundnut, Chilli powder ← Dry chillies | These are the raw traded form, so milling or roasting cost is not included. Used only with `--allow-proxy`, and always labelled PROXY |
| NONE | Sunflower oil, Salt & spice mix, all pouches, boxes and cartons | Not traded in mandis, so always MISSING |

The commodity names come from Agmarknet's usual naming. Check them against `--list-commodities` the first time you run the script.

**New tables and views:**
- `market_prices`: every fetched record, with date, market, variety, min/max/modal price and source. Duplicates are ignored, so history builds up each day.
- `rm_reference_prices`: one row per raw material per run, with its status, rate, price date, number of markets and remarks.
- `actual_purchase_rates`: genuine invoice rates only.
- `v_rm_cost_basis`: the price costing uses for each raw material.
- `v_product_reference_cost`: material cost per packet from real-sourced rates, with coverage %. Coverage is weighted by the standard rates. The view also lists missing and proxy-priced ingredients and the oldest and newest price dates.

**Connection to `live_feed.py`:** when the feed raises a purchase order, it uses the real rate if one exists. That is an invoice rate, or an Agmarknet rate no more than 7 days old and dated on or before the purchase-order date. Otherwise it uses a simulated rate. Every purchase line records this in `purchase_order_items.rate_source` (`ACTUAL_INVOICE …`, `MARKET_REFERENCE …` or `SIMULATED`), so real and simulated values never get mixed up.

**Tests (offline, no API key needed):** run `python -m unittest tests.test_live_prices -v`. The tests use made-up fixture prices on a temporary copy of the database and never write to `order_to_audit.db`.

## Business flow these tables represent

```
Salesman (mobile) → sales_orders / sales_order_items
      → Admin verifies → (stock available?) → invoices / invoice_items (GST) → dispatches
      → customer_payments → outstanding (invoices.balance_due)

Production plan → production_batches (expected vs actual, wastage)
      → production_material_consumption (BOM standard vs actual issue)
      → raw_material_stock_ledger (ISSUE) + finished_goods_stock_ledger (PRODUCTION)

Reorder level hit → purchase_orders / purchase_order_items → GRN → raw_material_stock_ledger (PURCHASE)
      → supplier_payments

Month end → expenses (overheads) + monthly_stock_audit (physical vs system) → audit reports
```

## Tables

### Master data
| Table | Rows | Key columns |
|---|---|---|
| company | 1 | name, GSTIN, state, FSSAI |
| users | 9 | user_id, role (Admin, Production Manager, Store Keeper, Accountant, Auditor, Salesman) |
| salesmen | 4 | salesman_id, territory, commission_pct |
| customers | 40 | customer_id, customer_type (Distributor / Retailer / Unregistered), gstin, state, credit_days, credit_limit, payment_behaviour* |
| suppliers | 7 | supplier_id, gstin (blank = unregistered, so no ITC), credit_days |
| products | 8 | product_id, net_weight_g, packets_per_carton, mrp, selling_rate (excluding GST), gst_rate, hsn_code, safety_stock |
| raw_materials | 16 | rm_id, uom, std_rate, gst_rate, reorder_level, reorder_qty, lead_time_days |
| bom_header | 8 | bom_id, product_id, batch_output_packets, batch_output_kg |
| bom_lines | 47 | bom_id, rm_id, qty_per_batch, qty_per_packet |
| opening_stock_raw_material / _finished_goods | 16 / 8 | stock on 01-Aug-2026 |

*`payment_behaviour` is a simulation hint (Prompt / Average / Slow / Defaulter). Your system should not need it. It is there so you can check whether your ageing report picks out the slow payers.

### Transactions
| Table | Rows | Notes |
|---|---|---|
| sales_orders | 506 | channel (Mobile App / WhatsApp / Phone), status: Dispatched, Pending Dispatch, Cancelled |
| sales_order_items | 1,353 | quantities in whole cartons |
| invoices | 454 | CGST+SGST for Tamil Nadu customers, IGST for Kerala and Karnataka; amount_paid, balance_due, payment_status |
| invoice_items | 1,189 | HSN, 2% trade discount for distributors, tax split |
| dispatches | 454 | vehicle, cartons, e-way bill number (for inter-state or invoices over ₹50,000) |
| customer_payments | 338 | includes part payments; mode UPI/NEFT/Cheque/Cash |
| purchase_orders / purchase_order_items | 64 / 67 | goods-receipt date, input GST, itc_eligible |
| supplier_payments | 53 | payments to suppliers (accounts payable) |
| production_batches | 512 | expected vs actual packets, wastage_packets, wastage_kg, yield_pct, wastage_reason, material_cost |
| production_material_consumption | 3,024 | per batch and material: standard_qty (BOM), actual_qty_issued, variance |
| raw_material_stock_ledger | 3,105 | OPENING / PURCHASE / PRODUCTION ISSUE with running balance and weighted-average rate |
| finished_goods_stock_ledger | 1,709 | OPENING / PRODUCTION / DISPATCH with running balance |
| monthly_stock_audit | 72 | physical count vs system count at each month end |
| expenses | 27 | monthly overheads split into Manufacturing overhead and Selling & admin |

## Built-in situations for your system to detect
- **Low-yield batches:** 18 batches have yield below 90% (burnt oil, power cut, sealing fault). Wastage reports should flag them.
- **Material over-consumption:** oil and flour are often issued above the BOM standard. Use `production_material_consumption.variance_qty` to see it.
- **Stock-count differences:** the month-end physical count sometimes falls short of the system balance (spillage, damaged packets). The ledger has *not* been adjusted, so your system should post the adjustment.
- **Diwali rush:** orders rise from mid-October, production runs at capacity, and 39 orders are still pending dispatch on 31-Oct.
- **Receivables:** some customers pay late, make part payments or default, which gives a realistic ageing report.
- **Unregistered supplier:** the vegetable mandi (V04) charges no GST, so there is no input tax credit.
- **Thin or negative margins:** once overheads are added, Potato Chips 100 g costs more to make than its selling price. The costing module should bring this out.

## Reference answers (use these to test your reports)

| Question | Answer |
|---|---|
| Orders received on 15-Oct-2026 | **7** |
| Packets manufactured, Oct-2026 | **35,703** (expected 37,240, from 186 batches) |
| Wastage, Oct-2026 | **1,537 packets = 326.4 kg** of finished product |
| Material cost of Oct production | **₹11,96,317** (excess over BOM standard: ₹20,481) |
| Sales Oct-2026 (taxable / invoice total) | **₹20,26,585.40 / ₹21,27,916** from 166 invoices |
| GST collected, Oct-2026 | CGST ₹36,222.92 + SGST ₹36,222.92 + IGST ₹28,883.54 = **₹1,01,329.38** |
| Input GST on purchases, Oct-2026 | **₹75,127.64** |
| Customer outstanding on 31-Oct-2026 | **₹23,74,427** (of which overdue: **₹7,23,097**) |
| Manufacturing overhead, Oct-2026 | **₹3,90,787.74** |

**Cost per packet, Oct-2026.** Material cost comes from the batches. Manufacturing overhead is shared out by kg produced.

| Product | Material/pkt | Overhead/pkt | Total cost/pkt | Selling rate |
|---|---|---|---|---|
| P01 Murukku 200 g | 20.14 | 10.66 | **30.80** | 42 |
| P02 Murukku 500 g | 48.41 | 26.64 | **75.05** | 98 |
| P03 Mixture 200 g | 30.20 | 10.66 | **40.86** | 45 |
| P04 Mixture 500 g | 74.99 | 26.64 | **101.63** | 105 |
| P05 Potato Chips 100 g | 20.89 | 5.33 | **26.22** | 25 ⚠ |
| P06 Banana Chips 200 g | 29.95 | 10.66 | **40.61** | 52 |
| P07 Mysore Pak 250 g | 70.64 | 13.32 | **83.97** | 110 |
| P08 Besan Laddu 250 g | 55.90 | 13.32 | **69.22** | 95 |

## Assumptions
- GST is 5% on all finished snacks and sweets (rates after the September 2025 GST rationalisation). Packing materials carry 18%. Fresh vegetables are nil-rated.
- The factory is in Tamil Nadu (state code 33). Sales to Kerala (32) and Karnataka (29) are inter-state and attract IGST.
- Raw materials are valued at weighted-average cost. Purchase prices drift up about 3% over the quarter.
- Capacity is 7 batches a day, with at most 2 batches of any one product. Sundays are holidays.
- An order is dispatched only when it can be filled completely (no partial dispatch). It is invoiced on the same day it is dispatched, at least 1 day after the order date.
