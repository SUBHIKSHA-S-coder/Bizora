# Order-to-Audit Management System — Phases 2 & 3

**Phase 2** (web application, authentication, role-based access) and **Phase 3** (ERP layout and live dashboard) are built on the existing dataset. No business record is created, changed or deleted. Phase 4 (business transactions) has not been started.

## Run (Windows, VS Code terminal)
```bat
cd order_to_audit
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
python app.py
```
Then open **http://127.0.0.1:5000**. On Linux or macOS, use `source venv/bin/activate` instead. To see live updates, run `python live_feed.py` in a second terminal while the dashboard is open.

## Demo accounts (password `Demo@2026`)
| Username | Role | Dashboard sections | Screens |
|---|---|---|---|
| `admin` | Admin | All | All modules; Users & Access; Security Log |
| `sm.arun` (also `sm.bala`, `sm.karthik`, `sm.dinesh`) | Salesman | Sales and receivables for **own territory only** | Sales Orders, Customers, Products & BOM |
| `prod.mgr` | Production Manager | Production, inventory, activity | Production, BOM, Inventory, Purchases, Costing, Market Prices, Reports, Orders (view) |
| `stores` | Store Keeper | Production, inventory, activity | Inventory, Purchases, Production, BOM, Market Prices |
| `accounts` | Accountant | Sales, inventory, receivables, activity | Orders, Customers, Billing, Payments, Costing, Market Prices, Audit, Reports, Purchases, Inventory, BOM |
| `auditor` | Auditor (read-only) | All | Every screen in view-only mode; Security Log |

The full permission matrix is in `services/permissions.py` and on the **Users & Access** page. Module screens show "Phase 4" placeholders with real record counts, and access to them is already enforced.

## Security
- **Password storage:** passwords are kept as salted scrypt hashes in a separate `user_credentials` table. Plain-text passwords are never stored or logged, and the `users` table is not modified.
- **Sign-in protection:** CSRF tokens on every form; a generic error message for a wrong username or password; the account locks for 15 minutes after 5 failed attempts; sign-out only by POST.
- **Sessions:** a fresh session on sign-in; HttpOnly, SameSite cookies; sign-out after 30 minutes idle and after 8 hours at most. Changing or resetting a password, or disabling an account, signs out that user's other sessions.
- **Authorisation on the server:** every page and the `/api/dashboard` endpoint check the role. The API returns only the sections the role may see, and salesman figures are filtered by territory in SQL. Denied attempts go to `auth_audit_log`.
- **Headers:** Content-Security-Policy with no inline scripts, X-Frame-Options, nosniff and no-store on signed-in pages.
- **Admin tools:** temporary-password reset (the user must then change it), unlock, enable or disable. If the admin is locked out, use `python manage_users.py set-password admin`.
- **Secret key:** created in `instance/secret_key` on first run. Do not share or commit it, or set `OTA_SECRET_KEY` instead.

## Database preservation
- `backups/order_to_audit_original.db` is a byte-identical copy of the original (SHA-256 `ff60c141…7b00ba`).
- The app adds only two **new** tables, `user_credentials` and `auth_audit_log`, and never alters an existing table.
- All dashboard and module queries use a read-only SQLite connection (`mode=ro` plus `query_only`), so they cannot write.
- `live_feed.py`, `live_prices.py` and their 8 tests are unchanged and still pass.

## Tests
`tests/test_phase23.py` adds 43 tests to the 8 existing ones:
- every route for every role, plus anonymous access;
- login, lockout, CSRF, session expiry, password change and reset;
- hash-only storage;
- dashboard figures checked against independent SQL and the README's October answers;
- territory scoping;
- table fingerprints before and after every role's full session;
- `live_feed.py` events showing on the dashboard.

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
