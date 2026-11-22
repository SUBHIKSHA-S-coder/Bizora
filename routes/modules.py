from flask import Blueprint, render_template, g, abort
from services import security, permissions
from services.db import read_only, table_exists

bp = Blueprint("modules", __name__)

# read-only record counts shown on each Phase 4 module page (real SQL, nothing written)
COUNTS = {   # module: [(label, table that must exist, SQL)]
    "orders": [("Sales orders", "sales_orders", "SELECT COUNT(*) FROM sales_orders"),
               ("Awaiting dispatch", "sales_orders", "SELECT COUNT(*) FROM sales_orders WHERE status='Pending Dispatch'")],
    "customers": [("Customers", "customers", "SELECT COUNT(*) FROM customers"), ("Salesmen", "salesmen", "SELECT COUNT(*) FROM salesmen")],
    "billing": [("Tax invoices", "invoices", "SELECT COUNT(*) FROM invoices"), ("Dispatches", "dispatches", "SELECT COUNT(*) FROM dispatches")],
    "production": [("Production batches", "production_batches", "SELECT COUNT(*) FROM production_batches"),
                   ("Material issue lines", "production_material_consumption", "SELECT COUNT(*) FROM production_material_consumption")],
    "bom": [("Products", "products", "SELECT COUNT(*) FROM products"), ("BOM lines", "bom_lines", "SELECT COUNT(*) FROM bom_lines")],
    "inventory": [("Raw & packing materials", "raw_materials", "SELECT COUNT(*) FROM raw_materials"),
                  ("Raw material ledger entries", "raw_material_stock_ledger", "SELECT COUNT(*) FROM raw_material_stock_ledger"),
                  ("Finished goods ledger entries", "finished_goods_stock_ledger", "SELECT COUNT(*) FROM finished_goods_stock_ledger")],
    "purchases": [("Purchase orders", "purchase_orders", "SELECT COUNT(*) FROM purchase_orders"), ("Suppliers", "suppliers", "SELECT COUNT(*) FROM suppliers")],
    "payments": [("Customer receipts", "customer_payments", "SELECT COUNT(*) FROM customer_payments"),
                 ("Supplier payments", "supplier_payments", "SELECT COUNT(*) FROM supplier_payments")],
    "costing": [("Expense entries", "expenses", "SELECT COUNT(*) FROM expenses"),
                ("Costed batches", "production_batches", "SELECT COUNT(*) FROM production_batches WHERE material_cost > 0")],
    "market": [("Real market price records", "market_prices", "SELECT COUNT(*) FROM market_prices")],
    "audit": [("Stock count lines", "monthly_stock_audit", "SELECT COUNT(*) FROM monthly_stock_audit"),
              ("Count differences", "monthly_stock_audit", "SELECT COUNT(*) FROM monthly_stock_audit WHERE difference <> 0")],
    "reports": [("Invoices available", "invoices", "SELECT COUNT(*) FROM invoices"), ("Batches available", "production_batches", "SELECT COUNT(*) FROM production_batches")],
}


@bp.route("/m/<module>")
@security.permission_required(lambda module: f"{module}.view")
def module(module):
    if module not in permissions.MODULES:
        abort(404)
    if module in permissions.MODULE_ENDPOINTS:            # built in Phase 4: go to the real screen
        from flask import redirect, url_for
        return redirect(url_for(permissions.MODULE_ENDPOINTS[module]))
    con = read_only(); stats = []
    for label, table, sql in COUNTS.get(module, []):
        stats.append((label, con.execute(sql).fetchone()[0] if table_exists(con, table) else 0))
    title, icon, section, desc, phase = permissions.MODULES[module]
    return render_template("modules/placeholder.html", key=module, title=title, icon=icon, section=section, desc=desc, phase=phase,
                           stats=stats, caps=permissions.capabilities(g.user["role"], module))
