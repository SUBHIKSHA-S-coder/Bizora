"""Role-based access control. One permission matrix drives BOTH the backend checks
(@permission_required on every route and API) and the sidebar, so a hidden menu item is never
the only protection.

Roles come from the existing users.role column (not modified)."""

ADMIN = "Admin"
SALESMAN = "Salesman"
PRODUCTION = "Production Manager"
STORE = "Store Keeper"
ACCOUNTANT = "Accountant"
AUDITOR = "Auditor (read-only)"
SUPERVISOR = "Production Supervisor"   # NIT role: receipts, issues, production runs, output and wastage on the floor
OWNER = "Owner"                        # NIT role: summary of everything, changes nothing
ROLES = [ADMIN, SALESMAN, PRODUCTION, STORE, ACCOUNTANT, AUDITOR, SUPERVISOR, OWNER]

# ---- permission catalogue -------------------------------------------------
# dashboard sections
DASH_SALES = "dashboard.sales"            # sales, GST, order counts
DASH_PRODUCTION = "dashboard.production"  # output, yield, wastage, recent batches
DASH_INVENTORY = "dashboard.inventory"    # stock value and stock alerts
DASH_RECEIVABLES = "dashboard.receivables"
DASH_ACTIVITY = "dashboard.activity"      # company-wide activity feed
DASH_OWNER = "dashboard.owner"            # owner summary: today's orders, stock, variance alerts, cost per packet, dues

# module screens: key -> (title, icon, section, description, phase)
MODULES = {
    "orders": ("Sales Orders", "cart3", "Sales", "Create orders in cartons, verify against stock and credit, cancel, track status.", 4),
    "customers": ("Customers", "people", "Sales", "Customer master: GSTIN, territory, credit days and credit limit.", 4),
    "billing": ("GST Billing & Dispatch", "receipt", "Sales", "Tax invoices with CGST/SGST or IGST, dispatch and delivery.", 4),
    "production": ("Production", "gear-wide-connected", "Operations", "Plan batches, issue BOM materials, record actual output and wastage.", 4),
    "bom": ("Products & BOM", "diagram-3", "Operations", "Product master and bill of materials with material requirement planning.", 4),
    "inventory": ("Inventory", "boxes", "Operations", "Raw material and finished goods stock with full stock ledgers.", 4),
    "purchases": ("Purchases", "truck", "Operations", "Purchase orders, goods received notes and supplier bills.", 4),
    "suppliers": ("Suppliers", "building", "Operations", "Supplier master: GSTIN (input tax credit), credit days.", 4),
    "payments": ("Payments", "cash-coin", "Finance", "Customer receipts, part payments and supplier payments.", 4),
    "costing": ("Costing", "calculator", "Finance", "Material cost, overhead allocation, cost per packet and margins.", 5),
    "livefeed": ("Live Feed", "broadcast", "Overview", "Simulated real-time business events from live_feed.py.", 5),
    "market": ("Market Prices", "graph-up-arrow", "Finance", "Real Agmarknet reference prices linked to BOM costing.", 5),
    "audit": ("Audit", "shield-check", "Control", "BOM variance, wastage, stock count differences and GST reconciliation.", 6),
    "reports": ("Reports", "file-earmark-bar-graph", "Control", "Sales, production, stock, GST and receivables reports with export.", 6),
    "assistant": ("AI Assistant", "stars", "Overview", "Ask business questions in plain English; answered from BIZORA's own data within your role.", 8),
    "forecast": ("Forecasts", "graph-up-arrow", "Control", "Tested sales forecasts and material run-out predictions.", 9),
}
# Built screens and their main page; modules not listed here still show the "coming in Phase N" page.
MODULE_ENDPOINTS = {"orders": "orders.index", "customers": "customers.index", "billing": "billing.index", "production": "production.index",
                    "bom": "products.index", "inventory": "inventory.index", "purchases": "purchases.index",
                    "suppliers": "suppliers.index", "payments": "payments.index",
                    "costing": "costing.index", "market": "market.index", "livefeed": "livefeed.index",
                    "audit": "audit.index", "reports": "reports.index",
                    "assistant": "assistant.index", "forecast": "forecast.index"}

# action permissions used by Phase 4 (in addition to <module>.view / <module>.edit)
ORDER_VERIFY = "orders.verify"            # verify or cancel any open order
ORDER_CANCEL_OWN = "orders.cancel_own"    # salesman: cancel own order before verification
PRODUCTION_ISSUE = "production.issue"     # store keeper issues BOM materials
PURCHASE_RECEIVE = "purchases.receive"    # goods received note (GRN)
SUPPLIER_PAY = "payments.supplier"        # pay suppliers
MARKET_MAPPING = "market.mapping"         # change ingredient <-> Agmarknet commodity mapping (admin)
ADMIN_USERS = "admin.users"
ADMIN_SECURITY_LOG = "admin.security_log"
RUN_OVERHEAD = "production.overheads"     # record labour / power / gas against a production run

_ALL_DASH = {DASH_SALES, DASH_PRODUCTION, DASH_INVENTORY, DASH_RECEIVABLES, DASH_ACTIVITY}


def _view(*mods):
    return {f"{m}.view" for m in mods}


def _edit(*mods):
    return {f"{m}.edit" for m in mods}


AUDIT_APPROVE = "audit.approve_adjustment"   # approve & post stock-count differences

ROLE_PERMISSIONS = {
    ADMIN: _ALL_DASH | _view(*MODULES) | (_edit(*MODULES) - {"livefeed.edit", "assistant.edit", "forecast.edit"})
           | {ADMIN_USERS, ADMIN_SECURITY_LOG, ORDER_VERIFY, PRODUCTION_ISSUE, PURCHASE_RECEIVE, SUPPLIER_PAY, MARKET_MAPPING, AUDIT_APPROVE,
              RUN_OVERHEAD, DASH_OWNER},
    SALESMAN: {DASH_SALES, DASH_RECEIVABLES}                                   # own territory only (see SCOPED_ROLES)
              | _view("orders", "customers", "bom", "assistant") | _edit("orders") | {ORDER_CANCEL_OWN},
    PRODUCTION: {DASH_PRODUCTION, DASH_INVENTORY, DASH_ACTIVITY}
                | _view("production", "bom", "inventory", "purchases", "suppliers", "costing", "market", "reports", "orders", "livefeed", "assistant", "forecast")
                | _edit("production"),
    STORE: {DASH_PRODUCTION, DASH_INVENTORY, DASH_ACTIVITY}
           | _view("inventory", "purchases", "suppliers", "production", "bom", "market", "livefeed", "reports", "assistant", "forecast")
           | _edit("inventory", "purchases") | {PRODUCTION_ISSUE, PURCHASE_RECEIVE},
    ACCOUNTANT: {DASH_SALES, DASH_INVENTORY, DASH_RECEIVABLES, DASH_ACTIVITY}
                | _view("orders", "customers", "billing", "payments", "costing", "market", "audit", "reports", "purchases", "suppliers",
                        "inventory", "bom", "livefeed", "assistant", "forecast")
                | _edit("billing", "payments", "costing", "market") | {SUPPLIER_PAY, AUDIT_APPROVE, RUN_OVERHEAD},
    AUDITOR: _ALL_DASH                                                          # sees everything, changes nothing
             | _view(*MODULES) | {ADMIN_SECURITY_LOG, DASH_OWNER},
    SUPERVISOR: {DASH_PRODUCTION, DASH_INVENTORY, DASH_ACTIVITY}
                | _view("production", "bom", "inventory", "purchases", "suppliers", "costing", "reports", "orders", "assistant", "forecast")
                | _edit("production", "inventory", "purchases") | {PRODUCTION_ISSUE, PURCHASE_RECEIVE, RUN_OVERHEAD},
    OWNER: _ALL_DASH | {DASH_OWNER} | (_view(*MODULES) - {"livefeed.view", "market.view"}),
}

# Roles whose sales/receivables data is limited to their own territory
SCOPED_ROLES = {SALESMAN}


def has(role, permission):
    return permission in ROLE_PERMISSIONS.get(role, set())


def nav_for(role):
    """Sidebar entries this role may open (built from the same matrix the backend enforces).
    Returns (section, endpoint, icon, label, module_key_or_None, phase_badge_or_None)."""
    items = [("Overview", "dashboard.index", "speedometer2", "Dashboard", None, None)]
    for key, (title, icon, section, _, phase) in MODULES.items():
        if has(role, f"{key}.view"):
            if key in MODULE_ENDPOINTS:
                items.append((section, MODULE_ENDPOINTS[key], icon, title, None, None))
            else:
                items.append((section, "modules.module", icon, title, key, f"Phase {phase}"))
    if has(role, ADMIN_USERS):
        items.append(("Administration", "admin.users", "person-gear", "Users & Access", None, None))
    if has(role, ADMIN_SECURITY_LOG):
        items.append(("Administration", "admin.security_log", "journal-lock", "Security Log", None, None))
    if has(role, ADMIN_SECURITY_LOG):
        items.append(("Administration", "admin.audit_trail", "clock-history", "Transaction Trail", None, None))
        items.append(("Administration", "assistant.log", "chat-square-text", "Assistant Log", None, None))
    order = ["Overview", "Sales", "Operations", "Finance", "Control", "Administration"]
    first = {"dashboard.index": 0, "assistant.index": 1}
    return sorted(items, key=lambda i: (order.index(i[0]), first.get(i[1], 2)))


def capabilities(role, module):
    """Human-readable list of what this role will be able to do in a module."""
    caps = []
    if has(role, f"{module}.view"): caps.append("View")
    if has(role, f"{module}.edit"): caps.append("Create & edit")
    if module == "orders" and has(role, ORDER_VERIFY): caps.append("Verify / cancel")
    if module == "production" and has(role, PRODUCTION_ISSUE): caps.append("Issue materials")
    if module == "purchases" and has(role, PURCHASE_RECEIVE): caps.append("Receive goods (GRN)")
    if module == "payments" and has(role, SUPPLIER_PAY): caps.append("Pay suppliers")
    if module == "inventory" and has(role, "inventory.edit"): caps.append("Enter physical stock counts")
    if module == "orders" and has(role, ORDER_CANCEL_OWN): caps.append("Cancel own unverified orders")
    if module == "audit" and has(role, AUDIT_APPROVE): caps.append("Approve stock adjustments")
    return caps
