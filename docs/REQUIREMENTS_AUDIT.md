# BIZORA against the NIT problem statement: requirement by requirement

**Status key**
* ✅ done and tested
* ◐ partly done (what is missing is stated)
* ✗ not done

**Evidence** names the screen, the code, or the test that proves it. `TB` = `tests/test_benchmark.py`, `T4` = `tests/test_phase4.py`, `T6` = `tests/test_phase6.py`, `T23` = `tests/test_phase23.py`.

## 3. Users and roles
| Requirement | Status | Evidence |
|---|---|---|
| Salesman (mobile, weak network): pick customer, add products, submit; own orders, status, customer-wise sales | ✅ | `/orders/new` at 390 px (`tools/mobile_check.py`, `docs/screenshots/`); salesman status labels and the territory scope test (`TB.SalesFlow.test_salesman_sees_simple_status`); "Sales this month / this FY" on Customers |
| Factory admin: receive, verify price/qty/stock, GST invoice, dispatch, payments | ✅ | `TB.Benchmark`, `T4.test_full_cycle_tamil_nadu_retailer` |
| Production supervisor: receipts, issues, runs, output, wastage | ✅ | role `Production Supervisor`, login `supervisor`; `TB.Roles.test_supervisor_and_owner` |
| Accountant / auditor read-only: pull and export reports | ✅ | role `Auditor (read-only)`; `T23.test_auditor_is_read_only`; exports `TB.test_reports_contain_the_benchmark` |
| Owner: today's orders, stock, variance alerts, cost per packet, dues | ✅ | Owner summary on the dashboard; read-only (`TB.Roles`) |
| Each role sees only what it needs | ✅ | one matrix (`services/permissions.py`) drives the server checks and the menu; every route × every role (`T23.RoleAccess`) |

## 4.1 Field order taking
| Requirement | Status | Evidence |
|---|---|---|
| Log in, select customer, add products with quantities | ✅ | packets or cartons, steppers, live total (`m2_order_form.png`) |
| Price from a price list; customer prices or schemes optional | ✅ / ◐ | product selling rate; distributor discount % (`app_settings`); no per-customer price list |
| Submitted straight to the factory | ✅ | `/api/orders` JSON + form post; audit row `ORDER_CREATED` |
| Offline orders saved and sent later | ✅ | localStorage queue, sync on `online`, idempotent `client_ref` (`TB.test_offline_orders_sync_once`; browser test with `set_offline`) |
| Status (submitted, approved, invoiced, dispatched) and customer-wise sales | ✅ | status tracker and labels; Customers columns |

## 4.2 Verification and GST billing
| Requirement | Status | Evidence |
|---|---|---|
| See incoming orders, edit qty or price, approve or reject | ✅ | *Save correction* (before/after in the audit trail), *Reject* with a reason (`TB.test_admin_edits_then_rejects`) |
| Stock coverage shown before approval | ✅ | "Items & stock check", shortage banner (`TB.DistributorB`) |
| GSTIN, HSN, taxable, CGST/SGST or IGST by place of supply, numbering per FY | ✅ | `INV/26-27/00001`; `TB.test_invoice_and_outstanding`, `TB.test_igst_when_stock_arrives` |
| PDF and share (WhatsApp / email) | ✅ | *Download PDF*; signed 7-day public PDF link in a `wa.me` message (`TB.test_whatsapp_share_link`) |
| Dispatch reduces FG stock; partial dispatch and returns optional | ✅ / ◐ | FG ledger `DISPATCH`; returns via credit note with goods returned; no partial dispatch |
| Payments against invoices, outstanding per customer | ✅ | part payments; ageing report |

## 4.3 BOM and production
| Requirement | Status | Evidence |
|---|---|---|
| BOM per product: standard qty per batch and expected yield | ✅ | `bom_header` / `bom_lines`; seed: 40 / 10 / 1.2 / 200 / 10 for 200 packets |
| Run records product, issue, expected, actual, wastage | ✅ | run screen; `production_batches`, `production_material_consumption`, `production_run_extras` |
| Saving a run moves both stocks automatically | ✅ | `TB.test_closing_balances`, `T4.test_plan_issue_complete` |
| Planned vs actual consumption and yield, flagged beyond tolerance | ✅ | `run_variance`; `TB.test_run_variance_and_flags` |
| Units: kg, g, litre, pieces, packets, cartons | ✅ (ml as well) | `services/units.py`; `TB.UnitsAndMoney.test_conversions`; spice issued as 1200 g in `TB.test_igst_when_stock_arrives` |

## 4.4 Inventory
| Requirement | Status | Evidence |
|---|---|---|
| Separate balances: raw, packaging, finished goods (WIP optional) | ✅ (no WIP) | packaging is a category of raw materials, shown separately in the stock summary and ledger; WIP is not modelled (assumption in the README) |
| Opening + receipts − issues ± adjustments = closing | ✅ | Stock summary with a Check column (`TB.test_reports_contain_the_benchmark`: no "MISMATCH") |
| Stock ledger with the source document for every movement | ✅ | `TB.Ledger.test_every_movement_has_a_source_document`, `test_balances_are_derived_from_movements` |
| Batch numbers and expiry | ◐ | run = batch `PB-nnnnn` on the FG ledger; shelf life on the product; no expiry or FEFO picking |

## 4.5 Costing
| Requirement | Status | Evidence |
|---|---|---|
| Material and packaging cost per run from purchase rates, method justified | ✅ | moving weighted average (`DESIGN_NOTE.md` §4); FIFO figure given for comparison |
| Labour, power, gas per run or month, allocation rule explained | ✅ | run overheads charged to the run; monthly expenses shared by kg produced |
| Cost per packet and margin per product | ✅ | ₹31.14, margin ₹18.86 (`TB.test_cost_per_packet`) |

## 4.6 Reports (date range; Excel/CSV and PDF)
| Requirement | Status | Report key(s) |
|---|---|---|
| Sales register, customer-wise, product-wise | ✅ | `sales_register`, `sales_by_customer`, `sales_by_product` |
| GST summary mapping to GSTR-1 / GSTR-3B | ✅ | `gst_summary`, `gstr1_b2b`, `gstr1_b2cs`, `hsn_summary`, `gstr3b`, `credit_notes` |
| Purchase register | ✅ | `purchase_register` |
| Stock summary and ledger (raw, packaging, FG) | ✅ | `stock_summary`, `stock_ledger` |
| Production report: planned vs actual, yield, wastage | ✅ | `production_run_report`, `run_cost_sheet` |
| Payments, collections, outstanding with ageing | ✅ | `receipts_register`, `customer_ageing`, `overdue_invoices` (+ the monthly audit pack in Excel and PDF) |
| Tally export (optional) | ✗ | |

## 5. Benchmark
All 11 checks pass: `run_benchmark.py` → `benchmark_results.md`; `TB.Benchmark.test_all_eleven_checks`. Decisions are explained in the README.

## 6. Scope tiers
* Must have: ✅ all.
* Should have: ✅ all.
* Stretch done: offline capture with sync; production planning from pending orders; reorder levels and low-stock alerts; Tamil and Tanglish questions in the AI assistant.
* Stretch not done: expiry and FEFO, GPS visit log, Tally, e-Invoice / e-Way Bill API, Tamil UI.

## 7. Technical expectations
| Requirement | Status | Evidence |
|---|---|---|
| Real database, explainable schema; stock from a ledger | ✅ | `schema.sql` + new tables in `services/transactions.py`; ER diagram in the design note |
| No float drift in money | ◐ | all arithmetic in `Decimal`, ROUND_HALF_UP per tax line (`TB.test_gst_maths_is_paise_exact`); stored as 2-dp REAL (known gap) |
| Traceability of every stock movement | ✅ | `TB.Ledger` |
| Audit trail; posted invoices cancelled by credit note | ✅ | `app_audit_trail` for every posting (`T4.test_every_write_is_audited_with_user`); `TB.test_posted_invoice_is_cancelled_by_credit_note` |
| Seed data for section 5 | ✅ | `seed_benchmark.py` (`TB.Seed`) |
| Deployability | ✅ | `docker compose up --build`; `python wsgi.py`; `render.yaml` |

## 8. Deliverables
| Deliverable | Status |
|---|---|
| Public repo with a real commit history | to push (history is made of logical commits, see `git log`) |
| README | ✅ `README.md` |
| Design note ≤ 2 pages | ✅ `DESIGN_NOTE.md` |
| Demo video ≤ 8 min | script ready: `DEMO_SCRIPT.md` (recording to do) |
| Live link or run command + test logins | ✅ run command; Render URL after deploy |
