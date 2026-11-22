"""Phase 6 report definitions - shared by the Audit page, the Reports screen and the exports.

Every report is a read-only SQL query (or a costing calculation) on the existing records.
Each declares the permission needed to run it, so a role only sees reports for data it may view.
"""
from datetime import date, timedelta
from . import costing as C, transactions as T

REPORTS = {}


def report(key, title, group, params, perm, description, totals=()):
    """perm: one permission, or a tuple meaning 'any of these' (audit reports are open to every role with audit.view)."""
    def deco(fn):
        REPORTS[key] = dict(key=key, title=title, group=group, params=params, perm=perm, description=description, fn=fn, totals=totals)
        return fn
    return deco


def allowed(role, rep):
    from .permissions import has
    perms = rep["perm"] if isinstance(rep["perm"], tuple) else (rep["perm"],)
    return any(has(role, x) for x in perms)


def q(con, sql, args=()):
    cur = con.execute(sql, args)
    return [c[0] for c in cur.description], [list(r) for r in cur.fetchall()]


GROUPS = ["Audit", "Sales & GST", "Receivables", "Production", "Costing", "Inventory", "Purchase", "Control"]


# ====================================================================== Audit (the plan's eight checks)
@report("bom_variance", "BOM standard vs actual consumption", "Audit", "range", ("production.view", "audit.view"),
        "Material issued against the BOM standard, by material. Positive variance = more material used than the recipe allows.",
        totals=("Excess cost Rs",))          # quantities are in different units - not added up
def _(con, p):
    return q(con, "SELECT c.rm_id AS 'Material ID', m.rm_name AS 'Material', m.uom AS 'UOM', ROUND(SUM(c.standard_qty),3) AS 'Standard qty', "
                  "ROUND(SUM(c.actual_qty_issued),3) AS 'Actual qty', ROUND(SUM(c.variance_qty),3) AS 'Variance qty', "
                  "ROUND(SUM(c.variance_qty)*100.0/SUM(c.standard_qty),2) AS 'Variance %', ROUND(SUM(c.variance_qty*c.rate),2) AS 'Excess cost Rs', "
                  "COUNT(DISTINCT c.batch_no) AS 'Batches' FROM production_material_consumption c JOIN raw_materials m USING(rm_id) "
                  "WHERE c.production_date BETWEEN ? AND ? GROUP BY c.rm_id ORDER BY 8 DESC", (p["start"], p["end"]))


@report("bom_variance_batches", "Batches with the largest material excess", "Audit", "range", ("production.view", "audit.view"),
        "Batch-level excess material cost (actual issue above BOM), largest first.", totals=("Excess cost Rs",))
def _(con, p):
    return q(con, "SELECT c.batch_no AS 'Batch', c.production_date AS 'Date', pr.product_name AS 'Product', "
                  "ROUND(SUM(c.variance_qty*c.rate),2) AS 'Excess cost Rs', GROUP_CONCAT(CASE WHEN c.variance_qty > 0 THEN m.rm_name || ' +' || c.variance_qty END, '; ') AS 'Over-issued' "
                  "FROM production_material_consumption c JOIN raw_materials m USING(rm_id) JOIN products pr ON pr.product_id=c.product_id "
                  "WHERE c.production_date BETWEEN ? AND ? GROUP BY c.batch_no HAVING SUM(c.variance_qty*c.rate) > 0 ORDER BY 4 DESC LIMIT 100",
             (p["start"], p["end"]))


@report("production_yield", "Production batches - yield & wastage", "Audit", "range", ("production.view", "audit.view"),
        "Every completed batch with expected vs actual output. Batches under 90% yield are flagged.",
        totals=("Expected", "Actual", "Wastage pkts", "Wastage kg", "Material cost Rs"))
def _(con, p):
    return q(con, "SELECT b.batch_no AS 'Batch', b.production_date AS 'Date', pr.product_name AS 'Product', b.expected_output_packets AS 'Expected', "
                  "b.actual_output_packets AS 'Actual', b.wastage_packets AS 'Wastage pkts', b.wastage_kg AS 'Wastage kg', b.yield_pct AS 'Yield %', "
                  "CASE WHEN b.yield_pct < 90 THEN 'LOW YIELD' ELSE '' END AS 'Flag', b.wastage_reason AS 'Reason', b.material_cost AS 'Material cost Rs' "
                  "FROM production_batches b JOIN products pr USING(product_id) WHERE b.actual_output_packets IS NOT NULL AND b.production_date BETWEEN ? AND ? "
                  "ORDER BY b.production_date, b.batch_no", (p["start"], p["end"]))


@report("wastage_by_product", "Yield & wastage by product", "Audit", "range", ("production.view", "audit.view"),
        "Expected vs actual output and wastage per product, with the material value lost.",
        totals=("Batches", "Expected", "Actual", "Wastage pkts", "Wastage kg", "Wastage cost Rs", "Low-yield batches"))
def _(con, p):
    return q(con, "SELECT pr.product_name AS 'Product', COUNT(*) AS 'Batches', SUM(b.expected_output_packets) AS 'Expected', "
                  "SUM(b.actual_output_packets) AS 'Actual', SUM(b.wastage_packets) AS 'Wastage pkts', ROUND(SUM(b.wastage_kg),2) AS 'Wastage kg', "
                  "ROUND(SUM(b.actual_output_packets)*100.0/SUM(b.expected_output_packets),2) AS 'Yield %', "
                  "ROUND(SUM(b.material_cost*b.wastage_packets*1.0/b.expected_output_packets),2) AS 'Wastage cost Rs', "
                  "SUM(CASE WHEN b.yield_pct < 90 THEN 1 ELSE 0 END) AS 'Low-yield batches' FROM production_batches b JOIN products pr USING(product_id) "
                  "WHERE b.actual_output_packets IS NOT NULL AND b.production_date BETWEEN ? AND ? GROUP BY b.product_id ORDER BY b.product_id",
             (p["start"], p["end"]))


def _stock_variance(con, p, item_type):
    name = "COALESCE(m.rm_name, pr.product_name)"
    return q(con, f"SELECT a.id AS 'Count ID', a.count_date AS 'Count date', a.item_id AS 'Item', {name} AS 'Name', "
                  "COALESCE(m.uom, 'packets') AS 'UOM', a.system_qty AS 'System qty', a.physical_qty AS 'Physical qty', a.difference AS 'Difference', "
                  "ROUND(a.difference * COALESCE(s.rate, CASE WHEN a.item_type='Raw Material' THEN m.std_rate ELSE "
                  "(SELECT SUM(b.material_cost)/SUM(b.actual_output_packets) FROM production_batches b WHERE b.product_id=a.item_id AND b.actual_output_packets > 0) END), 2) AS 'Value Rs', "
                  "a.remarks AS 'Remarks', a.counted_by AS 'Counted by', "
                  "CASE WHEN s.adjustment_ref IS NOT NULL THEN s.adjustment_ref || ' (' || s.posted_at || ')' WHEN a.difference <> 0 THEN 'NOT POSTED' ELSE '' END AS 'Adjustment' "
                  "FROM monthly_stock_audit a LEFT JOIN raw_materials m ON m.rm_id=a.item_id LEFT JOIN products pr ON pr.product_id=a.item_id "
                  "LEFT JOIN stock_adjustments s ON s.count_id=a.id WHERE a.item_type=? AND a.count_date BETWEEN ? AND ? "
                  "ORDER BY a.count_date DESC, ABS(a.difference) DESC", (item_type, p["start"], p["end"]))


@report("rm_stock_variance", "Raw material stock variance (physical vs system)", "Audit", "range", ("inventory.view", "audit.view"),
        "Physical counts against the ledger balance. 'NOT POSTED' differences are waiting for approval on the Audit page. "
        "Value uses the posting rate once posted, otherwise the standard rate.", totals=("Value Rs",))
def _(con, p):
    return _stock_variance(con, p, "Raw Material")


@report("fg_stock_variance", "Finished goods stock variance (physical vs system)", "Audit", "range", ("inventory.view", "audit.view"),
        "Physical packet counts against the finished-goods ledger. Value at average material cost per packet (posting rate once posted).", totals=("Difference", "Value Rs"))
def _(con, p):
    return _stock_variance(con, p, "Finished Good")


@report("purchase_vs_market", "Purchase rate vs real market reference", "Audit", "range", ("purchases.view", "audit.view"),
        "Rates paid on purchase orders compared with the real Agmarknet reference for the same material within 7 days before the order. "
        "Blank reference = no real price available - never estimated.")
def _(con, p):
    return q(con, """SELECT pi.po_no AS 'PO', po.po_date AS 'PO date', s.supplier_name AS 'Supplier', m.rm_name AS 'Material', pi.rate AS 'Purchase rate',
             ref.ref_rate_per_uom AS 'Market reference', ref.price_date AS 'Reference date',
             CASE WHEN ref.ref_rate_per_uom IS NOT NULL THEN ROUND((pi.rate - ref.ref_rate_per_uom)*100.0/ref.ref_rate_per_uom, 1) END AS 'Difference %',
             COALESCE(ref.match_type, '') AS 'Match'
             FROM purchase_order_items pi JOIN purchase_orders po USING(po_no) JOIN raw_materials m USING(rm_id) JOIN suppliers s ON s.supplier_id=po.supplier_id
             LEFT JOIN rm_reference_prices ref ON ref.id = (SELECT r.id FROM rm_reference_prices r WHERE r.rm_id=pi.rm_id AND r.status='AVAILABLE'
                 AND r.price_date BETWEEN date(po.po_date,'-7 day') AND po.po_date ORDER BY r.price_date DESC, r.id DESC LIMIT 1)
             WHERE po.po_date BETWEEN ? AND ? ORDER BY (ref.ref_rate_per_uom IS NULL), po.po_date, pi.po_no""", (p["start"], p["end"]))


# ====================================================================== Sales & GST
@report("gst_summary", "GST summary - output vs input", "Sales & GST", "range", "billing.view",
        "Output GST on sales invoices and input GST on purchases from GST-registered suppliers (ITC), by month.",
        totals=("Sales taxable Rs", "CGST", "SGST", "IGST", "Output GST", "Input GST (ITC)", "Net GST payable"))
def _(con, p):
    return q(con, """WITH s AS (SELECT substr(invoice_date,1,7) m, SUM(taxable_value) t, SUM(cgst) c, SUM(sgst) sg, SUM(igst) i FROM invoices
                                WHERE invoice_date BETWEEN ? AND ? GROUP BY m),
                          pu AS (SELECT substr(po_date,1,7) m, SUM(CASE WHEN itc_eligible='Yes' THEN cgst+sgst ELSE 0 END) itc FROM purchase_orders
                                 WHERE po_date BETWEEN ? AND ? GROUP BY m),
                          ms AS (SELECT m FROM s UNION SELECT m FROM pu)
                     SELECT ms.m AS 'Month', ROUND(COALESCE(s.t,0),2) AS 'Sales taxable Rs', ROUND(COALESCE(s.c,0),2) AS 'CGST', ROUND(COALESCE(s.sg,0),2) AS 'SGST',
                            ROUND(COALESCE(s.i,0),2) AS 'IGST', ROUND(COALESCE(s.c,0)+COALESCE(s.sg,0)+COALESCE(s.i,0),2) AS 'Output GST',
                            ROUND(COALESCE(pu.itc,0),2) AS 'Input GST (ITC)',
                            ROUND(COALESCE(s.c,0)+COALESCE(s.sg,0)+COALESCE(s.i,0)-COALESCE(pu.itc,0),2) AS 'Net GST payable'
                     FROM ms LEFT JOIN s USING(m) LEFT JOIN pu USING(m) ORDER BY ms.m""", (p["start"], p["end"], p["start"], p["end"]))


@report("hsn_summary", "HSN-wise summary (GSTR-1 style)", "Sales & GST", "range", "billing.view",
        "Quantity, taxable value and tax by HSN code and GST rate.", totals=("Qty (pkts)", "Taxable Rs", "CGST", "SGST", "IGST", "Total tax"))
def _(con, p):
    return q(con, "SELECT ii.hsn_code AS 'HSN', ii.gst_rate AS 'GST %', SUM(ii.qty_packets) AS 'Qty (pkts)', ROUND(SUM(ii.taxable_value),2) AS 'Taxable Rs', "
                  "ROUND(SUM(ii.cgst),2) AS 'CGST', ROUND(SUM(ii.sgst),2) AS 'SGST', ROUND(SUM(ii.igst),2) AS 'IGST', "
                  "ROUND(SUM(ii.cgst+ii.sgst+ii.igst),2) AS 'Total tax' FROM invoice_items ii JOIN invoices i USING(invoice_no) "
                  "WHERE i.invoice_date BETWEEN ? AND ? GROUP BY ii.hsn_code, ii.gst_rate ORDER BY ii.hsn_code", (p["start"], p["end"]))


@report("sales_register", "Sales register", "Sales & GST", "range", "billing.view", "Every tax invoice in the period with its GST split.",
        totals=("Taxable Rs", "CGST", "SGST", "IGST", "Invoice total Rs"))
def _(con, p):
    return q(con, "SELECT i.invoice_no AS 'Invoice', i.invoice_date AS 'Date', c.customer_name AS 'Customer', COALESCE(NULLIF(c.gstin,''),'Unregistered') AS 'GSTIN', "
                  "i.place_of_supply AS 'Place of supply', i.taxable_value AS 'Taxable Rs', i.cgst AS 'CGST', i.sgst AS 'SGST', i.igst AS 'IGST', "
                  "i.invoice_total AS 'Invoice total Rs', i.payment_status AS 'Payment' FROM invoices i JOIN customers c USING(customer_id) "
                  "WHERE i.invoice_date BETWEEN ? AND ? ORDER BY i.invoice_date, i.invoice_no", (p["start"], p["end"]))


@report("sales_by_product", "Sales by product", "Sales & GST", "range", "billing.view", "Packets sold and revenue per product.",
        totals=("Packets sold", "Taxable Rs"))
def _(con, p):
    return q(con, "SELECT pr.product_name AS 'Product', SUM(ii.qty_packets) AS 'Packets sold', ROUND(SUM(ii.taxable_value),2) AS 'Taxable Rs', "
                  "ROUND(SUM(ii.taxable_value)/SUM(ii.qty_packets),2) AS 'Avg rate Rs', COUNT(DISTINCT ii.invoice_no) AS 'Invoices' "
                  "FROM invoice_items ii JOIN invoices i USING(invoice_no) JOIN products pr USING(product_id) WHERE i.invoice_date BETWEEN ? AND ? "
                  "GROUP BY ii.product_id ORDER BY 3 DESC", (p["start"], p["end"]))


@report("orders_by_day", "Orders received by day", "Sales & GST", "range", "orders.view", "Daily count and value of orders, with cancellations.",
        totals=("Orders", "Order value Rs", "Cancelled"))
def _(con, p):
    return q(con, "SELECT o.order_date AS 'Date', COUNT(DISTINCT o.order_no) AS 'Orders', ROUND(SUM(i.line_amount),2) AS 'Order value Rs', "
                  "COUNT(DISTINCT CASE WHEN o.status='Cancelled' THEN o.order_no END) AS 'Cancelled' "
                  "FROM sales_orders o JOIN sales_order_items i USING(order_no) WHERE o.order_date BETWEEN ? AND ? GROUP BY o.order_date ORDER BY 1", (p["start"], p["end"]))


# ====================================================================== Receivables
@report("customer_ageing", "Customer outstanding & ageing", "Receivables", "asof", "payments.view",
        "Balance per customer on the chosen date (invoice total minus receipts up to that date), aged by days past due.",
        totals=("Not due", "1-30 days", "31-60 days", "61-90 days", "Over 90 days", "Total outstanding"))
def _(con, p):
    a = p["asof"]
    return q(con, """WITH bal AS (SELECT i.customer_id, i.due_date,
                    i.invoice_total - COALESCE((SELECT SUM(r.amount) FROM customer_payments r WHERE r.invoice_no=i.invoice_no AND r.receipt_date <= ?),0) AS b
                    FROM invoices i WHERE i.invoice_date <= ?)
             SELECT c.customer_id AS 'Customer ID', c.customer_name AS 'Customer', c.city AS 'City', c.credit_limit AS 'Credit limit',
             SUM(CASE WHEN bal.due_date >= ? THEN b ELSE 0 END) AS 'Not due',
             SUM(CASE WHEN julianday(?)-julianday(bal.due_date) BETWEEN 1 AND 30 THEN b ELSE 0 END) AS '1-30 days',
             SUM(CASE WHEN julianday(?)-julianday(bal.due_date) BETWEEN 31 AND 60 THEN b ELSE 0 END) AS '31-60 days',
             SUM(CASE WHEN julianday(?)-julianday(bal.due_date) BETWEEN 61 AND 90 THEN b ELSE 0 END) AS '61-90 days',
             SUM(CASE WHEN julianday(?)-julianday(bal.due_date) > 90 THEN b ELSE 0 END) AS 'Over 90 days',
             SUM(b) AS 'Total outstanding'
             FROM bal JOIN customers c USING(customer_id) WHERE b > 0 GROUP BY c.customer_id ORDER BY 10 DESC""", (a, a, a, a, a, a, a))


@report("overdue_invoices", "Overdue invoices", "Receivables", "asof", "payments.view",
        "Every invoice past its due date with a balance on the chosen date.", totals=("Balance Rs",))
def _(con, p):
    a = p["asof"]
    return q(con, """SELECT * FROM (SELECT i.invoice_no AS 'Invoice', i.invoice_date AS 'Date', c.customer_name AS 'Customer', i.due_date AS 'Due',
             CAST(julianday(?) - julianday(i.due_date) AS INTEGER) AS 'Days overdue', i.invoice_total AS 'Invoice total',
             i.invoice_total - COALESCE((SELECT SUM(r.amount) FROM customer_payments r WHERE r.invoice_no=i.invoice_no AND r.receipt_date <= ?),0) AS 'Balance Rs'
             FROM invoices i JOIN customers c USING(customer_id) WHERE i.invoice_date <= ? AND i.due_date < ?) WHERE "Balance Rs" > 0 ORDER BY 5 DESC""",
             (a, a, a, a))


@report("receipts_register", "Customer receipts", "Receivables", "range", "payments.view", "Payments received in the period.", totals=("Amount Rs",))
def _(con, p):
    return q(con, "SELECT r.receipt_no AS 'Receipt', r.receipt_date AS 'Date', c.customer_name AS 'Customer', r.invoice_no AS 'Invoice', r.amount AS 'Amount Rs', "
                  "r.mode AS 'Mode', r.reference AS 'Reference' FROM customer_payments r JOIN customers c USING(customer_id) "
                  "WHERE r.receipt_date BETWEEN ? AND ? ORDER BY r.receipt_date, r.receipt_no", (p["start"], p["end"]))


# ====================================================================== Production / Costing
@report("cost_sheet", "Cost sheet - cost per packet & margin", "Costing", "month", ("costing.view", "audit.view"),
        "Actual material cost of completed batches + manufacturing overhead shared by kg produced; margin at the list rate.",
        totals=("Batches", "Packets", "Material cost Rs", "Wastage cost Rs"))
def _(con, p):
    sheet = C.cost_sheet(con, p["month"])
    cols = ["Product", "Batches", "Packets", "Yield %", "Material cost Rs", "Wastage cost Rs", "Material/pkt", "Standard/pkt", "Overhead/pkt",
            "Cost/pkt", "List rate", "Margin/pkt", "Margin %"]
    keys = ["product_name", "batches", "packets", "yield_pct", "material_cost", "wastage_cost", "material_per_packet", "standard_material_per_packet",
            "overhead_per_packet", "cost_per_packet", "selling_rate", "margin_per_packet", "margin_pct"]
    return cols, [[r[k] for k in keys] for r in sheet["rows"]]


@report("market_cost_basis", "Raw material cost basis (real prices)", "Costing", None, "market.view",
        "Price used for each material: ACTUAL_INVOICE > MARKET_REFERENCE (Agmarknet) > MISSING. Missing prices are never estimated.")
def _(con, p):
    return q(con, "SELECT rm_id AS 'Material ID', rm_name AS 'Material', uom AS 'UOM', cost_basis AS 'Basis', rate_per_uom AS 'Rate', price_date AS 'Price date', "
                  "match_type AS 'Match', price_source AS 'Source', reference_remarks AS 'Remarks' FROM v_rm_cost_basis ORDER BY rm_id")


# ====================================================================== Inventory / Purchase
@report("rm_valuation", "Raw material stock valuation", "Inventory", None, "inventory.view",
        "Current ledger balance at weighted-average cost.", totals=("Value Rs",))
def _(con, p):
    bal, rates = T.rm_balances(con), T.rm_avg_rates(con)
    cols = ["Material ID", "Material", "Category", "UOM", "Balance", "Avg rate Rs", "Value Rs", "Reorder level", "Status"]
    rows = [[m["rm_id"], m["rm_name"], m["category"], m["uom"], round(bal.get(m["rm_id"], 0), 3), round(rates.get(m["rm_id"], 0), 2),
             round(bal.get(m["rm_id"], 0) * rates.get(m["rm_id"], 0), 2), m["reorder_level"], "REORDER" if bal.get(m["rm_id"], 0) < m["reorder_level"] else "OK"]
            for m in con.execute("SELECT * FROM raw_materials ORDER BY rm_id")]
    return cols, rows


@report("stock_movement", "Raw material movement (opening, in, out, closing)", "Inventory", "range", "inventory.view",
        "Ledger movements per material in the period. Opening + received - issued = closing (opening stock, purchases and count adjustments count as received).")
def _(con, p):
    return q(con, """SELECT m.rm_id AS 'Material ID', m.rm_name AS 'Material', m.uom AS 'UOM',
             ROUND(COALESCE((SELECT balance_qty FROM raw_material_stock_ledger l WHERE l.rm_id=m.rm_id AND l.txn_date < ? ORDER BY id DESC LIMIT 1),0),3) AS 'Opening',
             ROUND(COALESCE((SELECT SUM(qty_in) FROM raw_material_stock_ledger l WHERE l.rm_id=m.rm_id AND l.txn_date BETWEEN ? AND ?),0),3) AS 'Received',
             ROUND(COALESCE((SELECT SUM(qty_out) FROM raw_material_stock_ledger l WHERE l.rm_id=m.rm_id AND l.txn_date BETWEEN ? AND ?),0),3) AS 'Issued',
             ROUND(COALESCE((SELECT balance_qty FROM raw_material_stock_ledger l WHERE l.rm_id=m.rm_id AND l.txn_date <= ? ORDER BY id DESC LIMIT 1),0),3) AS 'Closing'
             FROM raw_materials m ORDER BY m.rm_id""", (p["start"], p["start"], p["end"], p["start"], p["end"], p["end"]))


@report("purchase_register", "Purchase register", "Purchase", "range", "purchases.view", "Purchase orders with input GST and payment status.",
        totals=("Taxable Rs", "GST Rs", "Total Rs"))
def _(con, p):
    return q(con, "SELECT po.po_no AS 'PO', po.po_date AS 'Date', s.supplier_name AS 'Supplier', po.supplier_invoice_no AS 'Supplier invoice', po.status AS 'Status', "
                  "po.grn_date AS 'GRN date', po.taxable_value AS 'Taxable Rs', ROUND(po.cgst+po.sgst,2) AS 'GST Rs', po.total_amount AS 'Total Rs', "
                  "po.itc_eligible AS 'ITC', po.payment_status AS 'Payment' FROM purchase_orders po JOIN suppliers s USING(supplier_id) "
                  "WHERE po.po_date BETWEEN ? AND ? ORDER BY po.po_date, po.po_no", (p["start"], p["end"]))


@report("supplier_payables", "Supplier payables", "Purchase", None, "purchases.view", "Goods received but not yet paid for.", totals=("Amount Rs",))
def _(con, p):
    return q(con, "SELECT po.po_no AS 'PO', s.supplier_name AS 'Supplier', po.grn_date AS 'GRN date', po.due_date AS 'Due', po.total_amount AS 'Amount Rs', "
                  "CAST(julianday(?) - julianday(po.due_date) AS INTEGER) AS 'Days past due' FROM purchase_orders po JOIN suppliers s USING(supplier_id) "
                  "WHERE po.status='Received' AND po.payment_status='Unpaid' ORDER BY po.due_date", (date.today().isoformat(),))


# ====================================================================== Control
@report("transaction_trail", "Transaction trail (changes made in the app)", "Control", "range", "admin.security_log",
        "Every business change made through the application: who, when, what changed.", totals=("Amount",))
def _(con, p):
    return q(con, "SELECT event_time AS 'Time', username AS 'User', role AS 'Role', action AS 'Action', module AS 'Module', reference_no AS 'Reference', "
                  "amount AS 'Amount', detail AS 'Detail' FROM app_audit_trail WHERE substr(event_time,1,10) BETWEEN ? AND ? ORDER BY id", (p["start"], p["end"]))



# ====================================================================== Phase 10 - NIT section 4.6 reports
@report("production_run_report", "Production report - planned vs actual per run", "Production", "range", ("production.view", "audit.view"),
        "Every completed run: each material's BOM quantity against what was actually used, and expected against actual output. "
        "FLAGGED = beyond the variance tolerance (ingredients and yield both ways; packaging only when over-used).",
        totals=("Cost Rs",))
def _(con, p):
    cols = ["Batch", "Date", "Product", "Item", "Planned", "Actual", "Unit", "Variance", "Variance %", "Flag", "Cost Rs"]
    rows = []
    for (bno,) in con.execute("SELECT batch_no FROM production_batches WHERE actual_output_packets IS NOT NULL AND production_date BETWEEN ? AND ? "
                              "ORDER BY production_date, batch_no", (p["start"], p["end"])).fetchall():
        v = T.run_variance(con, bno)
        b = v["batch"]
        for l in v["lines"]:
            rows.append([bno, b["production_date"], b["product_name"], l["rm_name"], l["standard"], l["actual"], l["uom"], l["variance"], l["pct"],
                         "FLAGGED" if l["flag"] else "", l["cost"]])
        y = v["yield_"]
        rows.append([bno, b["production_date"], b["product_name"], "OUTPUT (good packets)", y["expected"], y["actual"], "packets", y["actual"] - y["expected"],
                     y["pct"], "FLAGGED" if y["flag"] else "", None])
        if v["extras"] and v["extras"]["damaged_packaging"]:
            rows.append([bno, b["production_date"], b["product_name"], "Damaged pouches (in pouches used)", None, v["extras"]["damaged_packaging"], "pcs",
                         None, None, "", None])
    return cols, rows


@report("run_cost_sheet", "Cost per packet by production run", "Costing", "range", ("costing.view", "audit.view"),
        "Materials and packaging at moving weighted-average cost when issued + labour, power/gas and other overheads recorded for the run, "
        "divided by good packets. Margin against the selling price.", totals=("Raw materials Rs", "Packaging Rs", "Labour Rs", "Power/Gas Rs", "Other Rs", "Total Rs"))
def _(con, p):
    cols = ["Batch", "Date", "Product", "Good packets", "Raw materials Rs", "Packaging Rs", "Labour Rs", "Power/Gas Rs", "Other Rs", "Total Rs",
            "Cost per packet Rs", "Selling price Rs", "Margin per packet Rs", "Margin %"]
    rows = []
    for (bno, d) in con.execute("SELECT batch_no, production_date FROM production_batches WHERE actual_output_packets IS NOT NULL "
                                "AND production_date BETWEEN ? AND ? ORDER BY production_date, batch_no", (p["start"], p["end"])).fetchall():
        c = T.run_cost(con, bno)
        oh = c["overheads"]
        rows.append([bno, d, c["product"], c["good"], c["ingredients"], c["packaging"], oh.get("Labour", 0), oh.get("Power/Gas", 0), oh.get("Other", 0),
                     c["total"], c["per_packet"], c["selling_rate"], c["margin"], c["margin_pct"]])
    return cols, rows


def _stock_rows(con, p, ledger, id_col, items_sql, kind_of):
    out = []
    opening_types, rec_types, iss_types = ("OPENING",), ("PURCHASE", "PRODUCTION"), ("PRODUCTION ISSUE", "DISPATCH")
    for it in con.execute(items_sql).fetchall():
        iid = it[0]
        before = con.execute(f"SELECT balance_qty FROM {ledger} WHERE {id_col}=? AND txn_date < ? ORDER BY id DESC LIMIT 1", (iid, p["start"])).fetchone()
        mv = con.execute(f"SELECT txn_type, COALESCE(SUM(qty_in),0), COALESCE(SUM(qty_out),0) FROM {ledger} WHERE {id_col}=? AND txn_date BETWEEN ? AND ? "
                         "GROUP BY txn_type", (iid, p["start"], p["end"])).fetchall()
        opening = (before[0] if before else 0) + sum(i - o for t, i, o in mv if t in opening_types)
        receipts = sum(i for t, i, o in mv if t in rec_types)
        issues = sum(o for t, i, o in mv if t in iss_types)
        adj = sum(i - o for t, i, o in mv if t not in opening_types + rec_types + iss_types)
        close_row = con.execute(f"SELECT balance_qty FROM {ledger} WHERE {id_col}=? AND txn_date <= ? ORDER BY id DESC LIMIT 1", (iid, p["end"])).fetchone()
        closing = close_row[0] if close_row else 0
        ok = abs(opening + receipts - issues + adj - closing) < 0.0005
        out.append([kind_of(it), iid, it[1], it[2], round(opening, 3), round(receipts, 3), round(issues, 3), round(adj, 3), round(closing, 3),
                    "OK" if ok else "MISMATCH"])
    return out


@report("stock_summary", "Stock summary - raw, packaging and finished goods", "Inventory", "range", ("inventory.view", "audit.view"),
        "For every item: opening + receipts - issues or sales +/- adjustments = closing, all taken from the stock ledgers. "
        "'Check' confirms the equation holds for the ledger.")
def _(con, p):
    cols = ["Type", "Item ID", "Item", "Unit", "Opening", "Receipts", "Issues / sales", "Adjustments", "Closing", "Check"]
    rows = _stock_rows(con, p, "raw_material_stock_ledger", "rm_id", "SELECT rm_id, rm_name, uom, category FROM raw_materials ORDER BY category DESC, rm_id",
                       lambda it: "Packaging" if it[3] == T.PACKAGING else "Raw material")
    rows += _stock_rows(con, p, "finished_goods_stock_ledger", "product_id", "SELECT product_id, product_name, 'packets' FROM products ORDER BY product_id",
                        lambda it: "Finished goods")
    return cols, rows


SOURCE = {"OPENING": "Opening balance", "PURCHASE": "Purchase order / goods received", "PRODUCTION ISSUE": "Production run (material issue)",
          "PRODUCTION": "Production run (output)", "DISPATCH": "Tax invoice (dispatch)", "STOCK ADJUSTMENT": "Approved stock-count adjustment",
          "CREDIT NOTE RETURN": "Credit note (goods returned)"}


@report("stock_ledger", "Stock ledger - every movement with its source document", "Inventory", "range", ("inventory.view", "audit.view"),
        "All raw material, packaging and finished goods movements in date order. Each row names the document that caused it.")
def _(con, p):
    cols = ["Date", "Type", "Item", "Movement", "Source document", "Document no", "In", "Out", "Balance", "Unit"]
    rows = []
    for r in con.execute("SELECT l.id, l.txn_date, CASE WHEN m.category=? THEN 'Packaging' ELSE 'Raw material' END, m.rm_name, l.txn_type, l.reference_no, "
                         "l.qty_in, l.qty_out, l.balance_qty, m.uom FROM raw_material_stock_ledger l JOIN raw_materials m USING(rm_id) "
                         "WHERE l.txn_date BETWEEN ? AND ?", (T.PACKAGING, p["start"], p["end"])):
        rows.append((r[1], 0, r[0], [r[1], r[2], r[3], r[4], SOURCE.get(r[4], r[4]), r[5], r[6], r[7], r[8], r[9]]))
    for r in con.execute("SELECT l.id, l.txn_date, p.product_name, l.txn_type, l.reference_no, l.qty_in, l.qty_out, l.balance_qty FROM finished_goods_stock_ledger l "
                         "JOIN products p USING(product_id) WHERE l.txn_date BETWEEN ? AND ?", (p["start"], p["end"])):
        rows.append((r[1], 1, r[0], [r[1], "Finished goods", r[2], r[3], SOURCE.get(r[3], r[3]), r[4], r[5], r[6], r[7], "packets"]))
    return cols, [x[3] for x in sorted(rows, key=lambda x: (x[0], x[1], x[2]))]


@report("sales_by_customer", "Customer-wise sales", "Sales & GST", "range", "billing.view", "Invoices per customer in the period, with today's outstanding.",
        totals=("Invoices", "Packets", "Taxable Rs", "GST Rs", "Invoice total Rs", "Outstanding now Rs"))
def _(con, p):
    return q(con, "SELECT c.customer_name AS 'Customer', c.customer_type AS 'Type', c.state AS 'State', COUNT(DISTINCT i.invoice_no) AS 'Invoices', "
                  "(SELECT SUM(ii.qty_packets) FROM invoice_items ii JOIN invoices i2 USING(invoice_no) WHERE i2.customer_id=c.customer_id AND i2.invoice_date BETWEEN ? AND ?) AS 'Packets', "
                  "ROUND(SUM(i.taxable_value),2) AS 'Taxable Rs', ROUND(SUM(i.cgst+i.sgst+i.igst),2) AS 'GST Rs', SUM(i.invoice_total) AS 'Invoice total Rs', "
                  "(SELECT COALESCE(SUM(balance_due),0) FROM invoices i3 WHERE i3.customer_id=c.customer_id) AS 'Outstanding now Rs' "
                  "FROM invoices i JOIN customers c USING(customer_id) WHERE i.invoice_date BETWEEN ? AND ? GROUP BY c.customer_id ORDER BY 6 DESC",
             (p["start"], p["end"], p["start"], p["end"]))


@report("gstr1_b2b", "GSTR-1 - B2B invoices (registered customers)", "Sales & GST", "range", "billing.view",
        "Invoice-wise outward supplies to customers with a GSTIN, in the columns of GSTR-1 table 4. Cancelled invoices appear in the credit-note report.",
        totals=("Taxable value", "IGST", "CGST", "SGST"))
def _(con, p):
    return q(con, "SELECT c.gstin AS 'GSTIN of recipient', c.customer_name AS 'Receiver', i.invoice_no AS 'Invoice number', i.invoice_date AS 'Invoice date', "
                  "i.invoice_total AS 'Invoice value', c.state_code || '-' || i.place_of_supply AS 'Place of supply', ii.gst_rate AS 'Rate', "
                  "ROUND(SUM(ii.taxable_value),2) AS 'Taxable value', ROUND(SUM(ii.igst),2) AS 'IGST', ROUND(SUM(ii.cgst),2) AS 'CGST', ROUND(SUM(ii.sgst),2) AS 'SGST' "
                  "FROM invoices i JOIN invoice_items ii USING(invoice_no) JOIN customers c USING(customer_id) "
                  "WHERE i.invoice_date BETWEEN ? AND ? AND COALESCE(c.gstin,'') <> '' GROUP BY i.invoice_no, ii.gst_rate ORDER BY i.invoice_date, i.invoice_no",
             (p["start"], p["end"]))


@report("gstr1_b2cs", "GSTR-1 - B2C small (unregistered customers)", "Sales & GST", "range", "billing.view",
        "Supplies to customers without a GSTIN, summarised by place of supply and rate (GSTR-1 table 7).", totals=("Taxable value", "IGST", "CGST", "SGST"))
def _(con, p):
    return q(con, "SELECT c.state_code || '-' || i.place_of_supply AS 'Place of supply', CASE WHEN SUM(ii.igst) > 0 THEN 'Inter-state' ELSE 'Intra-state' END AS 'Type', "
                  "ii.gst_rate AS 'Rate', ROUND(SUM(ii.taxable_value),2) AS 'Taxable value', ROUND(SUM(ii.igst),2) AS 'IGST', ROUND(SUM(ii.cgst),2) AS 'CGST', "
                  "ROUND(SUM(ii.sgst),2) AS 'SGST' FROM invoices i JOIN invoice_items ii USING(invoice_no) JOIN customers c USING(customer_id) "
                  "WHERE i.invoice_date BETWEEN ? AND ? AND COALESCE(c.gstin,'') = '' GROUP BY i.place_of_supply, ii.gst_rate ORDER BY 1", (p["start"], p["end"]))


@report("credit_notes", "Credit notes (cancelled invoices)", "Sales & GST", "range", "billing.view",
        "Invoices cancelled by credit note - GSTR-1 table 9B (CDNR). The original invoices stay in the sales register.",
        totals=("Taxable Rs", "CGST", "SGST", "IGST", "Total Rs"))
def _(con, p):
    return q(con, "SELECT n.cn_no AS 'Credit note', n.cn_date AS 'Date', n.invoice_no AS 'Against invoice', c.customer_name AS 'Customer', "
                  "COALESCE(c.gstin,'') AS 'GSTIN', n.reason AS 'Reason', CASE WHEN n.goods_returned THEN 'Yes' ELSE 'No' END AS 'Goods returned', "
                  "n.taxable_value AS 'Taxable Rs', n.cgst AS 'CGST', n.sgst AS 'SGST', n.igst AS 'IGST', n.total AS 'Total Rs' "
                  "FROM credit_notes n JOIN customers c USING(customer_id) WHERE n.cn_date BETWEEN ? AND ? ORDER BY n.cn_date, n.cn_no", (p["start"], p["end"]))


@report("gstr3b", "GSTR-3B summary", "Sales & GST", "range", "billing.view",
        "3.1(a) outward taxable supplies less credit notes, 4(A) input tax credit from GST-registered suppliers, and the net tax payable by head.")
def _(con, p):
    s, e = p["start"], p["end"]
    o = con.execute("SELECT COALESCE(SUM(taxable_value),0), COALESCE(SUM(igst),0), COALESCE(SUM(cgst),0), COALESCE(SUM(sgst),0) FROM invoices "
                    "WHERE invoice_date BETWEEN ? AND ?", (s, e)).fetchone()
    try:
        n = con.execute("SELECT COALESCE(SUM(taxable_value),0), COALESCE(SUM(igst),0), COALESCE(SUM(cgst),0), COALESCE(SUM(sgst),0) FROM credit_notes "
                        "WHERE cn_date BETWEEN ? AND ?", (s, e)).fetchone()
    except Exception:
        n = (0, 0, 0, 0)
    itc = con.execute("SELECT COALESCE(SUM(CASE WHEN itc_eligible='Yes' THEN cgst ELSE 0 END),0), COALESCE(SUM(CASE WHEN itc_eligible='Yes' THEN sgst ELSE 0 END),0) "
                      "FROM purchase_orders WHERE po_date BETWEEN ? AND ? AND status='Received'", (s, e)).fetchone()
    net = [round(o[i] - n[i], 2) for i in range(4)]
    return (["Section", "Taxable value", "IGST", "CGST", "SGST"],
            [["3.1(a) Outward taxable supplies (invoices)", round(o[0], 2), round(o[1], 2), round(o[2], 2), round(o[3], 2)],
             ["Less: credit notes", -round(n[0], 2), -round(n[1], 2), -round(n[2], 2), -round(n[3], 2)],
             ["3.1(a) Net outward supplies", *net],
             ["4(A) Input tax credit (purchases received)", None, 0, round(itc[0], 2), round(itc[1], 2)],
             ["Tax payable (before set-off rules)", None, net[1], round(net[2] - itc[0], 2), round(net[3] - itc[1], 2)]])


# ====================================================================== running
def latest_month(con):
    last = con.execute("SELECT MAX(d) FROM (SELECT MAX(invoice_date) d FROM invoices UNION ALL SELECT MAX(production_date) FROM production_batches "
                       "WHERE actual_output_packets IS NOT NULL)").fetchone()[0] or date.today().isoformat()
    return last[:7]


def month_range(month):
    y, m = int(month[:4]), int(month[5:7])
    start = date(y, m, 1)
    end = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
    return start.isoformat(), end.isoformat()


def default_params(con):
    month = latest_month(con)
    start, end = month_range(month)
    return dict(start=start, end=end, month=month, asof=end)


def clean_params(con, args):
    p = default_params(con)
    for k in ("start", "end", "asof"):
        v = args.get(k)
        if v:
            try:
                p[k] = date.fromisoformat(v).isoformat()
            except ValueError:
                pass
    m = args.get("month")
    if m and len(m) == 7 and m[4] == "-" and m[:4].isdigit() and m[5:].isdigit() and 1 <= int(m[5:]) <= 12:
        p["month"] = m
    if p["start"] > p["end"]:
        p["start"], p["end"] = p["end"], p["start"]
    return p


def run(con, key, params):
    rep = REPORTS[key]
    cols, rows = rep["fn"](con, params)
    totals = None
    if rep["totals"] and rows:
        totals = [None] * len(cols)
        for i, c in enumerate(cols):
            if c in rep["totals"]:
                totals[i] = round(sum((r[i] or 0) for r in rows), 2)
    return dict(report=rep, cols=cols, rows=rows, totals=totals, params=params)


def period_label(rep, p):
    if rep["params"] == "range": return f"{p['start']} to {p['end']}"
    if rep["params"] == "month": return f"Month {p['month']}"
    if rep["params"] == "asof": return f"As on {p['asof']}"
    return f"As on {date.today().isoformat()} (current)"


# ====================================================================== audit summary (headline figures for the Audit page and the pack cover)
def audit_summary(con, start, end):
    one = lambda sql, *a: con.execute(sql, a).fetchone()
    sales = one("SELECT COUNT(*), COALESCE(SUM(taxable_value),0), COALESCE(SUM(cgst+sgst+igst),0) FROM invoices WHERE invoice_date BETWEEN ? AND ?", start, end)
    itc = one("SELECT COALESCE(SUM(CASE WHEN itc_eligible='Yes' THEN cgst+sgst ELSE 0 END),0), COALESCE(SUM(taxable_value),0) FROM purchase_orders "
              "WHERE po_date BETWEEN ? AND ?", start, end)
    prod = one("SELECT COUNT(*), COALESCE(SUM(expected_output_packets),0), COALESCE(SUM(actual_output_packets),0), COALESCE(SUM(wastage_packets),0), "
               "COALESCE(SUM(wastage_kg),0), COALESCE(SUM(CASE WHEN yield_pct < 90 THEN 1 ELSE 0 END),0) FROM production_batches "
               "WHERE actual_output_packets IS NOT NULL AND production_date BETWEEN ? AND ?", start, end)
    excess = one("SELECT COALESCE(SUM(variance_qty*rate),0), COALESCE(SUM(CASE WHEN variance_qty>0 THEN variance_qty*rate ELSE 0 END),0) "
                 "FROM production_material_consumption WHERE production_date BETWEEN ? AND ?", start, end)
    counts = one("SELECT COUNT(*), COALESCE(SUM(CASE WHEN a.difference<>0 THEN 1 ELSE 0 END),0), "
                 "COALESCE(SUM(CASE WHEN a.difference<>0 AND s.id IS NULL THEN 1 ELSE 0 END),0) FROM monthly_stock_audit a "
                 "LEFT JOIN stock_adjustments s ON s.count_id=a.id WHERE a.count_date BETWEEN ? AND ?", start, end)
    unposted_all = one("SELECT COUNT(*) FROM monthly_stock_audit a LEFT JOIN stock_adjustments s ON s.count_id=a.id WHERE a.difference<>0 AND s.id IS NULL")[0]
    ar = one("""SELECT COALESCE(SUM(b),0), COALESCE(SUM(CASE WHEN due_date < ? THEN b END),0), COUNT(CASE WHEN due_date < ? THEN 1 END) FROM
                (SELECT i.due_date, i.invoice_total - COALESCE((SELECT SUM(r.amount) FROM customer_payments r WHERE r.invoice_no=i.invoice_no AND r.receipt_date <= ?),0) b
                 FROM invoices i WHERE i.invoice_date <= ?) WHERE b > 0""", end, end, end, end)
    with_ref = one("""SELECT COUNT(*), COALESCE(SUM(CASE WHEN EXISTS (SELECT 1 FROM rm_reference_prices r WHERE r.rm_id=pi.rm_id AND r.status='AVAILABLE'
                      AND r.price_date BETWEEN date(po.po_date,'-7 day') AND po.po_date) THEN 1 ELSE 0 END),0)
                      FROM purchase_order_items pi JOIN purchase_orders po USING(po_no) WHERE po.po_date BETWEEN ? AND ?""", start, end)
    month = start[:7]
    sheet = C.cost_sheet(con, month) if start[:7] == end[:7] else None
    return dict(start=start, end=end, invoices=sales[0], sales=round(sales[1], 2), output_gst=round(sales[2], 2), input_gst=round(itc[0], 2),
                net_gst=round(sales[2] - itc[0], 2), purchases=round(itc[1], 2), batches=prod[0], expected=prod[1], output=prod[2], wastage=prod[3],
                wastage_kg=round(prod[4], 2), yield_pct=round(prod[2] * 100 / prod[1], 2) if prod[1] else 0, low_yield=prod[5],
                net_variance=round(excess[0], 2), excess_cost=round(excess[1], 2), counts=counts[0], count_diffs=counts[1], unposted=counts[2],
                unposted_all=unposted_all, outstanding=round(ar[0], 2), overdue=round(ar[1], 2), overdue_invoices=ar[2],
                po_lines=with_ref[0], po_lines_with_reference=with_ref[1],
                loss_makers=sheet["totals"]["loss_makers"] if sheet else None, cost_warnings=sheet["warnings"] if sheet else [])


PACK = ["gst_summary", "gstr3b", "gstr1_b2b", "gstr1_b2cs", "credit_notes", "hsn_summary", "sales_register", "sales_by_customer", "sales_by_product",
        "purchase_register", "stock_summary", "stock_ledger", "production_run_report", "run_cost_sheet", "production_yield", "wastage_by_product", "bom_variance",
        "rm_stock_variance", "fg_stock_variance", "purchase_vs_market", "cost_sheet", "customer_ageing", "overdue_invoices", "receipts_register",
        "stock_movement", "rm_valuation", "supplier_payables", "market_cost_basis", "transaction_trail"]
