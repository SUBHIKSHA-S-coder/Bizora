# BIZORA design note

## 1. Data model

```mermaid
erDiagram
    CUSTOMERS ||--o{ SALES_ORDERS : places
    SALESMEN ||--o{ CUSTOMERS : "territory of"
    SALES_ORDERS ||--|{ SALES_ORDER_ITEMS : has
    SALES_ORDERS ||--o| INVOICES : "becomes"
    INVOICES ||--|{ INVOICE_ITEMS : has
    INVOICES ||--o| DISPATCHES : "shipped by"
    INVOICES ||--o{ CUSTOMER_PAYMENTS : "settled by"
    INVOICES ||--o| CREDIT_NOTES : "cancelled by"
    SUPPLIERS ||--o{ PURCHASE_ORDERS : supplies
    PURCHASE_ORDERS ||--|{ PURCHASE_ORDER_ITEMS : has
    PRODUCTS ||--|| BOM_HEADER : "made by"
    BOM_HEADER ||--|{ BOM_LINES : "needs"
    RAW_MATERIALS ||--o{ BOM_LINES : "used in"
    PRODUCTS ||--o{ PRODUCTION_BATCHES : "run as"
    PRODUCTION_BATCHES ||--|{ PRODUCTION_MATERIAL_CONSUMPTION : "planned vs actual"
    PRODUCTION_BATCHES ||--o{ BATCH_OVERHEADS : "labour, gas"
    PRODUCTION_BATCHES ||--o| PRODUCTION_RUN_EXTRAS : "damaged, cartons"
    RAW_MATERIALS ||--o{ RAW_MATERIAL_STOCK_LEDGER : "moves"
    PRODUCTS ||--o{ FINISHED_GOODS_STOCK_LEDGER : "moves"
    PURCHASE_ORDERS ||--o{ RAW_MATERIAL_STOCK_LEDGER : "receipt (PURCHASE)"
    PRODUCTION_BATCHES ||--o{ RAW_MATERIAL_STOCK_LEDGER : "issue"
    PRODUCTION_BATCHES ||--o{ FINISHED_GOODS_STOCK_LEDGER : "output"
    INVOICES ||--o{ FINISHED_GOODS_STOCK_LEDGER : "dispatch"
    STOCK_ADJUSTMENTS ||--o{ RAW_MATERIAL_STOCK_LEDGER : "count difference"
```

Packaging (pouches, cartons) is a raw-material **category**, so it has the same ledger, BOM lines and costing as ingredients. Each document ties back to the ledger rows it caused through `reference_no`:

| Document | Ledger reference |
|---|---|
| purchase | `PO-0001` |
| production run | `PB-00001` |
| invoice | `INV/26-27/00001` |
| stock-count adjustment | `ADJ-…` |
| credit note | `CN/26-27/0001` |
| opening balance | `OB-…` |

Every posting writes an `app_audit_trail` row, with user, role, time and before/after JSON.

## 2. Stock is a ledger, never an overwritten number

* **Every movement appends one ledger row.** The row holds `qty_in`, `qty_out`, the source document and the running `balance_qty`.
* **Balances come from the ledger.** The current balance is the newest row's running balance. The row is written inside a `BEGIN IMMEDIATE` transaction that first reads the previous balance, so two postings cannot interleave.
* **A movement that would make stock negative is refused.**
* **The running balance can always be checked.** A test replays every row (Σ in − Σ out per item) and compares it with the stored balance. The stock summary report does the same per period: opening + receipts − issues ± adjustments = closing, with a check column.
* **Physical counts never overwrite stock.** They post an adjustment, and only after an accountant approves it.

**Units.** Each material has one stock unit (kg, litre or pcs). Entry can be in a compatible unit: g for kg, ml for litre. `services/units.py` converts with `Decimal` and refuses kg ↔ litre and fractional pieces. Finished goods are stored in packets. Orders can be taken in packets or cartons (× `packets_per_carton`), and quantities are shown as "238 packets = 11 cartons + 18 loose".

## 3. How BOM consumption is computed

For a run of *n* batches of product P with BOM B (`batch_output_packets` = 200):

1. **Plan.** Standard quantity per material = `qty_per_batch × n`. Expected output = `200 × n`.
2. **Issue (ingredients).** The supervisor enters the actual quantity of each ingredient, in any compatible unit. It is converted to the stock unit and posted as a `PRODUCTION ISSUE` ledger row.
3. **Output.** The supervisor enters good packets, damaged pouches and cartons used.
   * Finished goods are posted: `PRODUCTION`, + good packets.
   * Packaging is issued at this point, because only now is the real number known. Pouches = good packets + damaged pouches. Cartons = cartons used (default ⌊good ÷ 20⌋ full cartons; the rest are shown as loose packets).
4. **Variance** per material = (actual − standard) ÷ standard × 100.
   * Ingredients are flagged when |variance| > tolerance (3%, `app_settings`).
   * Packaging is flagged only when actual > standard. Fewer pouches because fewer packets were made is not waste.
   * **Yield** variance = (actual − expected) ÷ expected, flagged both ways.
   * Wastage = expected − good packets, shown in packets and in kg (packets × net weight).

**Benchmark:**
* Oil (10.5 − 10) ÷ 10 = **+5% flagged**.
* Yield (188 − 200) ÷ 200 = **−6% flagged**.
* Pouches 194 vs 200 (−3%) and cartons 9 vs 10 are shown but not flagged.
* Wastage is 12 packets (2.4 kg).

**Production plan.** Net need = open orders + safety stock − finished stock − output already in progress. Batches suggested = ⌈net need ÷ batch size⌉. For Distributor B: 32 → 1 batch.

## 4. Costing and valuation

**Valuation: moving weighted average.** Each receipt recomputes the material's average:

> (balance before × old average + qty received × purchase rate) ÷ new balance

An issue is costed at the average at that moment, and the rate is stored on the consumption row to 4 decimals. A later purchase therefore never changes the cost of an earlier run. Reasons for this method:
* Flour and oil from different deliveries are mixed in one bin, so FIFO layers do not exist physically.
* The average is stable, and an auditor can check it by hand.

For flour: (100 × 42 + 60 × 45) ÷ 160 = 43.125/kg, so 40 kg = ₹1,725. For comparison, FIFO gives ₹1,680 and a cost per packet of ₹30.90.

**Overheads, two rules:**

* **Run overheads.** Labour, power/gas and other costs entered against a run are charged 100% to that run. They are known per run, so no allocation key is needed.
* **Monthly overheads.** Rent, salaries and other expenses not tied to a run are shared over the month's products by **kg produced**. Frying time and oil, the main cost drivers, scale with weight rather than packet count.

**Cost per packet of a run** = (ingredients + packaging actually used + run overheads) ÷ good packets. Damaged pouches and lost yield therefore raise the cost instead of disappearing.

Benchmark: (3,435 + 620 + 1,800) ÷ 188 = **₹31.14**; margin against ₹50 = ₹18.86 (37.7%). The monthly cost sheet adds the shared monthly overheads to the run figures, and flags a month with none recorded instead of guessing.

## 5. Money and GST

All money arithmetic uses `Decimal` (`services/money.py`), rounded ROUND_HALF_UP to the paisa at each tax line:
* taxable = qty × rate × (1 − discount);
* GST is split by place of supply: intra-state → CGST = SGST = taxable × rate ÷ 2, each rounded; inter-state → IGST;
* the invoice total is rounded to the rupee with an explicit round-off line.

Values are stored as 2-decimal REAL in the original tables. This is a known limitation; integer paise would be the production choice.

Invoice numbers restart each financial year (`INV/26-27/00001`). A posted invoice is never edited or deleted. A credit note reverses it, optionally returns the goods to stock, and appears as a negative in GSTR-3B.

## 6. Extending the model: a 500 g pack on the same recipe

Today the BOM is per product and mixes recipe and packaging. The clean change:

* split the BOM into a **recipe** (ingredients per kg of dough, owned by the product family "Murukku") and a **pack BOM** per SKU (one pouch, 1/20 carton, net weight 0.2 or 0.5 kg);
* a run then produces kg of murukku that is packed into one or more SKUs;
* standard ingredients = kg packed × recipe; standard packaging = packets × pack BOM.

Ledger, valuation and variance code stay as they are. Only the standard quantities are calculated differently.
