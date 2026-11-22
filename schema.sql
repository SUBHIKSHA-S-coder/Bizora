-- BIZORA core schema (the business tables of the original dataset).
-- The application adds its own tables at start-up (see services/*.py SCHEMA blocks).
-- Used by seed_benchmark.py to build an empty database for the NIT section 5 benchmark.

CREATE TABLE IF NOT EXISTS company (
  company_name TEXT,
  gstin TEXT,
  address TEXT,
  city TEXT,
  state TEXT,
  fssai_license TEXT,
  financial_year TEXT,
  phone TEXT
);

CREATE TABLE IF NOT EXISTS users (
  user_id TEXT PRIMARY KEY,
  username TEXT,
  full_name TEXT,
  role TEXT,
  is_active INTEGER
);

CREATE TABLE IF NOT EXISTS salesmen (
  salesman_id TEXT PRIMARY KEY,
  user_id TEXT,
  name TEXT,
  phone TEXT,
  territory TEXT,
  commission_pct REAL,
  FOREIGN KEY (user_id) REFERENCES users(user_id)
);

CREATE TABLE IF NOT EXISTS customers (
  customer_id TEXT PRIMARY KEY,
  customer_name TEXT,
  customer_type TEXT,
  gstin TEXT,
  phone TEXT,
  city TEXT,
  state TEXT,
  state_code TEXT,
  salesman_id TEXT,
  credit_days INTEGER,
  credit_limit INTEGER,
  payment_behaviour TEXT,
  FOREIGN KEY (salesman_id) REFERENCES salesmen(salesman_id)
);

CREATE TABLE IF NOT EXISTS suppliers (
  supplier_id TEXT PRIMARY KEY,
  supplier_name TEXT,
  gstin TEXT,
  city TEXT,
  state TEXT,
  supplies TEXT,
  credit_days INTEGER
);

CREATE TABLE IF NOT EXISTS products (
  product_id TEXT PRIMARY KEY,
  product_name TEXT,
  category TEXT,
  net_weight_g INTEGER,
  packets_per_carton INTEGER,
  mrp INTEGER,
  selling_rate INTEGER,
  gst_rate INTEGER,
  hsn_code TEXT,
  shelf_life_days INTEGER,
  safety_stock INTEGER
);

CREATE TABLE IF NOT EXISTS raw_materials (
  rm_id TEXT PRIMARY KEY,
  rm_name TEXT,
  category TEXT,
  uom TEXT,
  std_rate REAL,
  gst_rate INTEGER,
  hsn_code TEXT,
  default_supplier_id TEXT,
  reorder_level INTEGER,
  reorder_qty INTEGER,
  lead_time_days INTEGER,
  FOREIGN KEY (default_supplier_id) REFERENCES suppliers(supplier_id)
);

CREATE TABLE IF NOT EXISTS bom_header (
  bom_id TEXT PRIMARY KEY,
  product_id TEXT,
  version TEXT,
  batch_output_packets INTEGER,
  batch_output_kg REAL,
  effective_from DATE,
  is_active INTEGER,
  FOREIGN KEY (product_id) REFERENCES products(product_id)
);

CREATE TABLE IF NOT EXISTS bom_lines (
  bom_line_id TEXT PRIMARY KEY,
  bom_id TEXT,
  product_id TEXT,
  rm_id TEXT,
  rm_name TEXT,
  qty_per_batch REAL,
  uom TEXT,
  qty_per_packet REAL,
  FOREIGN KEY (bom_id) REFERENCES bom_header(bom_id),
  FOREIGN KEY (product_id) REFERENCES products(product_id),
  FOREIGN KEY (rm_id) REFERENCES raw_materials(rm_id)
);

CREATE TABLE IF NOT EXISTS opening_stock_raw_material (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  as_on DATE,
  rm_id TEXT,
  qty INTEGER,
  rate REAL,
  value REAL,
  FOREIGN KEY (rm_id) REFERENCES raw_materials(rm_id)
);

CREATE TABLE IF NOT EXISTS opening_stock_finished_goods (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  as_on DATE,
  product_id TEXT,
  qty INTEGER,
  FOREIGN KEY (product_id) REFERENCES products(product_id)
);

CREATE TABLE IF NOT EXISTS sales_orders (
  order_no TEXT PRIMARY KEY,
  order_date DATE,
  order_time TEXT,
  customer_id TEXT,
  salesman_id TEXT,
  channel TEXT,
  status TEXT,
  verified_by TEXT,
  verified_date DATE,
  remarks TEXT,
  invoice_no TEXT,
  FOREIGN KEY (customer_id) REFERENCES customers(customer_id),
  FOREIGN KEY (salesman_id) REFERENCES salesmen(salesman_id)
);

CREATE TABLE IF NOT EXISTS sales_order_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  order_no TEXT,
  product_id TEXT,
  qty_packets INTEGER,
  rate INTEGER,
  line_amount REAL,
  FOREIGN KEY (order_no) REFERENCES sales_orders(order_no),
  FOREIGN KEY (product_id) REFERENCES products(product_id)
);

CREATE TABLE IF NOT EXISTS invoices (
  invoice_no TEXT PRIMARY KEY,
  invoice_date DATE,
  order_no TEXT,
  customer_id TEXT,
  place_of_supply TEXT,
  supply_type TEXT,
  taxable_value REAL,
  cgst REAL,
  sgst REAL,
  igst REAL,
  round_off REAL,
  invoice_total INTEGER,
  due_date DATE,
  generated_by TEXT,
  amount_paid INTEGER,
  balance_due INTEGER,
  payment_status TEXT,
  FOREIGN KEY (order_no) REFERENCES sales_orders(order_no),
  FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE IF NOT EXISTS invoice_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  invoice_no TEXT,
  product_id TEXT,
  hsn_code TEXT,
  qty_packets INTEGER,
  rate INTEGER,
  discount_pct REAL,
  taxable_value REAL,
  gst_rate INTEGER,
  cgst REAL,
  sgst REAL,
  igst REAL,
  line_total REAL,
  FOREIGN KEY (invoice_no) REFERENCES invoices(invoice_no),
  FOREIGN KEY (product_id) REFERENCES products(product_id)
);

CREATE TABLE IF NOT EXISTS dispatches (
  dispatch_no TEXT PRIMARY KEY,
  dispatch_date DATE,
  invoice_no TEXT,
  order_no TEXT,
  vehicle_no TEXT,
  driver_name TEXT,
  no_of_cartons INTEGER,
  eway_bill_no TEXT,
  delivery_status TEXT,
  FOREIGN KEY (invoice_no) REFERENCES invoices(invoice_no),
  FOREIGN KEY (order_no) REFERENCES sales_orders(order_no)
);

CREATE TABLE IF NOT EXISTS customer_payments (
  receipt_no TEXT PRIMARY KEY,
  receipt_date DATE,
  customer_id TEXT,
  invoice_no TEXT,
  amount INTEGER,
  mode TEXT,
  reference TEXT,
  collected_by TEXT,
  recorded_by TEXT,
  FOREIGN KEY (customer_id) REFERENCES customers(customer_id),
  FOREIGN KEY (invoice_no) REFERENCES invoices(invoice_no)
);

CREATE TABLE IF NOT EXISTS purchase_orders (
  po_no TEXT PRIMARY KEY,
  po_date DATE,
  supplier_id TEXT,
  supplier_invoice_no TEXT,
  expected_date DATE,
  grn_date DATE,
  status TEXT,
  taxable_value REAL,
  cgst REAL,
  sgst REAL,
  total_amount INTEGER,
  itc_eligible TEXT,
  due_date DATE,
  payment_status TEXT,
  FOREIGN KEY (supplier_id) REFERENCES suppliers(supplier_id)
);

CREATE TABLE IF NOT EXISTS purchase_order_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  po_no TEXT,
  rm_id TEXT,
  ordered_qty INTEGER,
  received_qty INTEGER,
  received_date DATE,
  uom TEXT,
  rate REAL,
  taxable_value REAL,
  gst_rate INTEGER,
  cgst REAL,
  sgst REAL,
  line_total REAL,
  FOREIGN KEY (po_no) REFERENCES purchase_orders(po_no),
  FOREIGN KEY (rm_id) REFERENCES raw_materials(rm_id)
);

CREATE TABLE IF NOT EXISTS supplier_payments (
  payment_no TEXT PRIMARY KEY,
  payment_date DATE,
  supplier_id TEXT,
  po_no TEXT,
  amount INTEGER,
  mode TEXT,
  recorded_by TEXT,
  FOREIGN KEY (supplier_id) REFERENCES suppliers(supplier_id),
  FOREIGN KEY (po_no) REFERENCES purchase_orders(po_no)
);

CREATE TABLE IF NOT EXISTS production_batches (
  batch_no TEXT PRIMARY KEY,
  production_date DATE,
  product_id TEXT,
  bom_id TEXT,
  shift TEXT,
  supervisor TEXT,
  expected_output_packets INTEGER,
  actual_output_packets INTEGER,
  wastage_packets INTEGER,
  wastage_kg REAL,
  yield_pct REAL,
  wastage_reason TEXT,
  material_cost REAL,
  material_cost_per_packet REAL,
  qc_status TEXT,
  labour_hours REAL,
  FOREIGN KEY (product_id) REFERENCES products(product_id),
  FOREIGN KEY (bom_id) REFERENCES bom_header(bom_id)
);

CREATE TABLE IF NOT EXISTS production_material_consumption (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_no TEXT,
  production_date DATE,
  product_id TEXT,
  rm_id TEXT,
  standard_qty REAL,
  actual_qty_issued REAL,
  variance_qty REAL,
  variance_pct REAL,
  rate REAL,
  actual_cost REAL,
  FOREIGN KEY (batch_no) REFERENCES production_batches(batch_no),
  FOREIGN KEY (product_id) REFERENCES products(product_id),
  FOREIGN KEY (rm_id) REFERENCES raw_materials(rm_id)
);

CREATE TABLE IF NOT EXISTS raw_material_stock_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  txn_date DATE,
  rm_id TEXT,
  txn_type TEXT,
  reference_no TEXT,
  qty_in REAL,
  qty_out REAL,
  rate REAL,
  balance_qty REAL,
  FOREIGN KEY (rm_id) REFERENCES raw_materials(rm_id)
);

CREATE TABLE IF NOT EXISTS finished_goods_stock_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  txn_date DATE,
  product_id TEXT,
  txn_type TEXT,
  reference_no TEXT,
  qty_in INTEGER,
  qty_out INTEGER,
  balance_qty INTEGER,
  FOREIGN KEY (product_id) REFERENCES products(product_id)
);

CREATE TABLE IF NOT EXISTS monthly_stock_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  count_date DATE,
  item_type TEXT,
  item_id TEXT,
  system_qty REAL,
  physical_qty REAL,
  difference REAL,
  counted_by TEXT,
  verified_by TEXT,
  remarks TEXT
);

CREATE TABLE IF NOT EXISTS expenses (
  expense_id TEXT PRIMARY KEY,
  expense_date DATE,
  month TEXT,
  category TEXT,
  cost_type TEXT,
  paid_to TEXT,
  amount REAL,
  gst_rate INTEGER,
  gst_amount REAL,
  payment_mode TEXT
);
