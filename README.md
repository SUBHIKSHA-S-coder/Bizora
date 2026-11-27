# BIZORA – Order-to-Audit system for a small snack manufacturer

Shortlisting task, Centre for Digital Infrastructure, NIT Tiruchirappalli.

BIZORA takes a murukku factory from a salesman's phone order to the auditor's month-end pack. Every transaction is entered once, at its source, and posts to stock, production, costing and accounts. The two loops in the problem statement meet at finished-goods stock:

* **Sales loop.** The salesman orders on his phone (it works offline). The admin verifies the order against free stock. The GST invoice and dispatch then reduce finished-goods stock, and payments reduce the customer's outstanding.
* **Production loop.** Purchase and GRN add raw stock. Materials are issued to a run against the BOM, and the output adds finished goods. Planned vs actual consumption is shown for every material, with flags beyond a tolerance, and the run gets a cost per packet.

**The section 5 benchmark passes all 11 checks.** It runs end to end through the real screens, each step by the right role, in `run_benchmark.py`. It is also asserted in `tests/test_benchmark.py`. The numbers are [below](#benchmark-results).

| | |
|---|---|
| Design note (ER diagram, stock and BOM maths, costing) | [`DESIGN_NOTE.md`](DESIGN_NOTE.md) |
| 8-minute demo script | [`DEMO_SCRIPT.md`](DEMO_SCRIPT.md) |
| Requirement-by-requirement audit against the problem statement | [`docs/REQUIREMENTS_AUDIT.md`](docs/REQUIREMENTS_AUDIT.md) |
| Benchmark output (generated) | [`benchmark_results.md`](benchmark_results.md) |
| Demo video | https://drive.google.com/file/d/12nI4WGk5ZhtgJGnDatcucJpRHBjU2ZIR/view?usp=sharing |
| Live link | https://bizora-ffn5.onrender.com |

---

## Run it

### One command with Docker
```bash
docker compose up --build
```
Open http://localhost:8000. It starts on the **section 5 master data**, so you can do the nine steps yourself. To start with the nine steps already done:
```bash
BIZORA_DATASET=benchmark-run docker compose up --build
```
To start again from clean data, run `docker compose down -v`.

### Without Docker (Windows PowerShell; on macOS/Linux use `source venv/bin/activate`)
```powershell
python -m venv venv
venv\Scripts\activate
python -m pip install -r requirements.txt
python wsgi.py                                   # section 5 master data, http://127.0.0.1:5000
```
For the larger development dataset use `$env:BIZORA_DATASET="full"; python wsgi.py`, or the old command `python app.py`.

### Rerun the benchmark and the tests
```powershell
python run_benchmark.py                          # seeds a fresh database, runs the 9 steps as each role, prints the 11 checks
python run_benchmark.py --keep-db bench.db       # keep the database afterwards to look at it in the app
python seed_benchmark.py --db mine.db            # only the section 5 master data (refuses to overwrite without --force)
python -m unittest discover -s tests             # 217 tests, about 4 minutes
```

### Test logins (password `Demo@2026` for every account)
| Username | Role | Device it is designed for | Can do |
|---|---|---|---|
| `salesman.a` | Salesman A (Tamil Nadu territory: Retailer A) | phone | place orders for own customers (online or offline), see own orders, status and customer-wise sales |
| `salesman.b` | Salesman B (Karnataka territory: Distributor B) | phone | same, for his own customers only |
| `admin` | Factory admin | desktop | verify, edit or reject orders; GST invoice and dispatch; payments; credit notes; masters; users |
| `supervisor` | Production supervisor | desktop or tablet | purchases and goods received, material issues, production runs, output and wastage, run overheads |
| `auditor` | Accountant / auditor, read-only | desktop | every report, with Excel / CSV / PDF export, the monthly audit pack and the audit trail; changes nothing |
| `owner` | Owner, read-only | any | owner summary: today's orders, stock, variance alerts, cost per packet, dues |

A wrong password five times locks the account for 15 minutes. Passwords are stored only as hashes.

### Hosting (Render)
`render.yaml` deploys the Docker image as a free web service with `BIZORA_DATASET=benchmark-run`. **The free plan has no persistent disk**, so the SQLite file is rebuilt from the seed on every deploy, restart or wake-up after idling. For a review demo that is a feature: every reviewer starts from the same data. For real use, attach a disk and point `OTA_DATABASE` at it, or move to PostgreSQL.

---

## Stack and why

**Python + Flask + SQLite**, with server-rendered pages and a small **PWA** (manifest, service worker and an offline order queue) for the salesman.

* **Server-rendered.** Business rules like stock, GST and variance live in one place, the server. One codebase serves the phone and the desktop.
* **No app-store install.** A PWA gives the salesman offline order capture without installing anything.
* **SQLite.** It gives real transactions (`BEGIN IMMEDIATE` on every posting) in a single file the panel can copy, inspect and reseed. The schema is plain SQL, so moving to PostgreSQL is mostly a driver change.

Other libraries:
* `reportlab` writes the invoice and report PDFs.
* `openpyxl` writes the Excel exports.
* `decimal` from the standard library does all money arithmetic.

---

## Features against the section 6 tiers

**Must have: all done.**

| Requirement | Where |
|---|---|
| Login with roles (8 roles; the 5 NIT roles have the logins above) | `services/permissions.py`: one matrix drives both the server checks and the menu |
| Product, customer, raw-material and BOM masters | Products & BOM, Customers, Inventory screens |
| Mobile-friendly order entry and admin approval | `/orders/new` (packets or cartons, stepper buttons, live total), `/orders/<no>` (stock check, edit, approve, reject) |
| GST invoice as PDF | GSTIN, HSN, CGST+SGST or IGST by place of supply, numbering per financial year (`INV/26-27/00001`), round-off |
| Production run that moves both stocks | Issue posts raw-material ledger rows; output posts the finished-goods row and the packaging used |
| Planned vs actual consumption and yield | Run screen and the Production report, flagged beyond the tolerance (3%) |
| Stock summary and stock ledger | Opening + receipts − issues ± adjustments = closing, with a check column; every ledger row names its source document |
| Sales register and stock report, exportable | Every report exports to Excel, CSV and PDF |

**Should have: all done.**
* Purchases and suppliers, with GRN against the supplier invoice.
* Payments, outstanding and ageing.
* Cost per packet with overheads.
* GST summary in GSTR-1 (B2B, B2C small, HSN) and GSTR-3B shape.
* Variance alerts.
* Owner dashboard.

**Stretch: done**
* **Offline order capture with sync.** Orders are queued on the phone and sent when the network returns. Duplicates are refused by a client reference.
* **Production planning from pending orders.** For Distributor B's shortage the production screen shows a net need of 32 packets and suggests 1 batch.
* **Reorder levels and low-stock alerts** for raw materials.
* **Tamil questions.** The AI Business Assistant accepts questions in Tamil and Tanglish and answers from the database within the role's permissions. It is an extra; nothing in the benchmark depends on it.

**Stretch: not done.** Expiry dates and FEFO dispatch, GPS visit log, Tally XML, e-Invoice / e-Way Bill API, and a Tamil user interface. Batch numbers are kept: every run is a batch, `PB-nnnnn`, on the finished-goods ledger. See [known gaps](#known-gaps).

---

## Benchmark results

Produced by `python run_benchmark.py`. Each step is an HTTP request made as the role that would do it:
* the supervisor does the purchase, the run and the overheads;
* `salesman.a` and `salesman.b` place the orders on the mobile order API;
* the admin verifies, invoices, dispatches and records the payment;
* the auditor exports the reports.

| Check | Expected | BIZORA | |
|---|---|---|---|
| Flour closing balance | 120 kg | 120 kg | ✅ |
| Oil closing balance | 19.5 L | 19.5 L | ✅ |
| Pouches closing balance | 306 | 306 | ✅ |
| Finished goods after run | 238 | 238 | ✅ |
| Finished goods after Retailer A dispatch | 88 | 88 | ✅ |
| Yield variance | −6%, flagged | −6.0%, FLAGGED | ✅ |
| Oil consumption variance | +5%, flagged | +5.0%, FLAGGED | ✅ |
| Retailer A invoice | 7,500 + 187.50 + 187.50 = 7,875 | `INV/26-27/00001`: 7,500.00 + CGST 187.50 + SGST 187.50 = **7,875.00** | ✅ |
| Retailer A outstanding | 3,875 | 3,875 | ✅ |
| Distributor B order | shortage of 32 flagged; IGST if invoiced | "shortage of **32 packets**"; tax preview IGST 300.00; dispatch refused | ✅ |
| Cost per packet | your figure + method | **₹31.14** (moving weighted average; labour and gas charged to the run) | ✅ |

Not in the checks, but also produced: spice mix 5 − 1.2 = **3.8 kg**; cartons 30 − 9 = **21**; 188 packets = 9 cartons + 8 loose.

### Cost per packet: ₹31.14
| Item | Qty | Rate | ₹ |
|---|---|---|---|
| Flour | 40 kg | 43.125 (weighted average) | 1,725.00 |
| Cooking oil | 10.5 L | 140 | 1,470.00 |
| Salt and spice mix | 1.2 kg | 200 | 240.00 |
| 200 g pouch | 194 (188 packed + 6 damaged) | 2.50 | 485.00 |
| Carton | 9 | 15 | 135.00 |
| Labour (entered against the run) | | | 1,200.00 |
| Gas / power (entered against the run) | | | 600.00 |
| **Total ÷ 188 good packets** | | | **5,855.00 → 31.14** |

Margin at the ₹50 selling price is ₹18.86 per packet (37.7%). The rules behind these figures:

* **Valuation: moving weighted average.** After the purchase, flour is (100 × 42 + 60 × 45) ÷ 160 = ₹43.125/kg. This was chosen over FIFO because a snack factory mixes flour from different deliveries in one bin. With FIFO the 40 kg would come from the ₹42 opening stock and the cost would be **₹30.90**. Last purchase price (₹45/kg) would give ₹31.54.
* **Overheads.** Labour and gas entered against a run are charged to that run in full and divided by its good packets. Overheads for the month that are not tied to a run (rent, salaries) are shared across products by kg produced (see the design note). In the benchmark only the two run overheads exist.
* **Packaging is charged as used, not as planned.** That means 194 pouches and 9 cartons, so the six damaged pouches are part of the cost.

### Where a number needed a decision (no differences from the expected results)
1. **Pouches 306.** Packaging is issued when the output is recorded, not with the ingredients: pouches = good packets + damaged pouches (188 + 6 = 194), cartons = cartons actually used (9). The supervisor leaves the packaging lines blank at the issue step.
2. **Packaging variance.** Pouches are −3% and cartons −10% against the BOM. They are shown but not flagged: using less packaging because fewer packets were made is not wastage. Packaging is flagged only when more is used than planned. Ingredients are flagged in both directions.
3. **Distributor B.** The salesman is not blocked: his order is recorded, and the order screen tells him there is no free stock and it will be made. The admin sees "shortage of 32 packets" before approving. Approving is allowed, so the order joins the production plan, but **invoice and dispatch are refused** until stock covers it. When a second batch is produced, the invoice comes out as ₹6,000 + IGST ₹300 = ₹6,300, because Karnataka differs from Tamil Nadu. A test does exactly this.
4. **Distributor discount.** The app supports a distributor discount (2% in the development data). It is set to **0** for the benchmark so that both customers buy at the ₹50 list price.
5. **Purchase GST on flour.** It is taken as 0% (loose atta, GST-exempt), so the purchase costs ₹2,700. The stock value is the same either way, because input GST is credited, not added to cost.
6. **Names and details not in section 5.** Customer GSTINs, cities, credit terms, the supplier and the salesmen's territories are invented. They are listed in `seed_benchmark.py`.

---

## Assumptions
* One factory, in Tamil Nadu. Prices are before GST, and the invoice total is rounded to the rupee with a round-off line.
* A batch is one run of one product at its BOM size. Work in progress is not a separate stock: issued materials belong to the run until its output is recorded.
* Free stock = finished stock − stock reserved by verified orders. Salesmen see free stock, admins see both.
* Tolerance is 3% (`app_settings.variance_tolerance_pct`). Yield is flagged in both directions.
* A salesman sees only his own territory's customers and orders. Owner and auditor are read-only.
* Posted invoices are never edited or deleted: they are cancelled by a credit note (`CN/26-27/0001`), optionally returning the goods to stock. An invoice that already has payments must be settled or refunded first.
* Times are India time (Asia/Kolkata), even on a UTC server.
* All data is invented. The optional Agmarknet market-price screen reads public government prices as *reference* prices and never uses them as paid prices.

## Known gaps
* **Money is calculated in `Decimal` and stored as 2-decimal `REAL`.** All arithmetic (line value, GST split, round-off, payments) uses `Decimal` with ROUND_HALF_UP to the paisa, and tests check paise-exact results. The values are stored in the original dataset's REAL columns, rounded to 2 decimals. Moving those columns to integer paise means rebuilding the original tables, which this project chose not to do. It would be the first change for production use.
* **No expiry or FEFO.** Products have a shelf life and runs have batch numbers and dates, but dispatch does not pick by batch.
* **One pack size per BOM.** A 500 g pack sharing the 200 g recipe needs the BOM split into a dough recipe (per kg) and a packing recipe (per pack size); see the design note.
* **The tolerance has no settings screen.** It is one row in `app_settings`.
* **Partial dispatch** and customer-specific price lists are not built. Partial *payments* are.
* **Hosting.** SQLite with one gunicorn worker. Fine for one factory; PostgreSQL for more.
* No GPS check-in, Tally export or e-Invoice API.

## Project layout
```
app.py, wsgi.py          app factory; production / local entry point (dataset choice, seeding)
seed_benchmark.py        section 5 master data          run_benchmark.py   the 9 steps + 11 checks
schema.sql               the original 26 tables          services/transactions.py   every posting (orders, runs, invoices, ...)
services/units.py        kg/g, litre/ml, pcs, packets/cartons      services/money.py   Decimal GST and rounding
services/reports.py      31 reports                      services/permissions.py    role matrix
routes/, templates/      screens                          static/js/order.js, sw.js  mobile order page, offline queue
tests/                   217 tests (tests/test_benchmark.py = section 5)     tools/mobile_check.py  390 px browser check
```
Earlier phase notes are in [`docs/PHASE_HISTORY.md`](docs/PHASE_HISTORY.md).
