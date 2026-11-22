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
ROLES = [ADMIN, SALESMAN, PRODUCTION, STORE, ACCOUNTANT, AUDITOR]

# ---- permission catalogue -------------------------------------------------
# dashboard sections
DASH_SALES = "dashboard.sales"            # sales, GST, order counts
DASH_PRODUCTION = "dashboard.production"  # output, yield, wastage, recent batches
DASH_INVENTORY = "dashboard.inventory"    # stock value and stock alerts
DASH_RECEIVABLES = "dashboard.receivables"
DASH_ACTIVITY = "dashboard.activity"      # company-wide activity feed

# module screens (Phase 4 builds the actions; Phase 2-3 enforces access already)
MODULES = {
    # key: (title, icon, section, description)
    "orders": ("Sales Orders", "cart3", "Sales", "Create orders in cartons, verify against stock and credit, cancel, track status."),
    "customers": ("Customers", "people", "Sales", "Customer master: GSTIN, territory, credit days and credit limit."),
    "billing": ("GST Billing & Dispatch", "receipt", "Sales", "Tax invoices with CGST/SGST or IGST, dispatch and e-way bill details."),
    "production": ("Production", "gear-wide-connected", "Operations", "Plan batches, issue BOM materials, record actual output and wastage."),
    "bom": ("Products & BOM", "diagram-3", "Operations", "Product master and bill of materials with material requirement planning."),
    "inventory": ("Inventory", "boxes", "Operations", "Raw material and finished goods stock, ledgers and physical counts."),
    "purchases": ("Purchases", "truck", "Operations", "Purchase orders, goods received notes and supplier management."),
    "payments": ("Payments", "cash-coin", "Finance", "Customer receipts, part payments, ageing and supplier payments."),
    "costing": ("Costing", "calculator", "Finance", "Material cost, overhead allocation, cost per packet and margins."),
    "market": ("Market Prices", "graph-up-arrow", "Finance", "Real Agmarknet reference prices linked to BOM costing."),
    "audit": ("Audit", "shield-check", "Control", "BOM variance, wastage, stock count differences and GST reconciliation."),
    "reports": ("Reports", "file-earmark-bar-graph", "Control", "Sales, production, stock, GST and receivables reports with export."),
}
ADMIN_USERS = "admin.users"
ADMIN_SECURITY_LOG = "admin.security_log"

_ALL_DASH = {DASH_SALES, DASH_PRODUCTION, DASH_INVENTORY, DASH_RECEIVABLES, DASH_ACTIVITY}


def _view(*mods):
    return {f"{m}.view" for m in mods}


def _edit(*mods):
    return {f"{m}.edit" for m in mods}


ROLE_PERMISSIONS = {
    ADMIN: _ALL_DASH | _view(*MODULES) | _edit(*MODULES) | {ADMIN_USERS, ADMIN_SECURITY_LOG, "orders.verify"},
    SALESMAN: {DASH_SALES, DASH_RECEIVABLES}                                   # own territory only (see SCOPED_ROLES)
              | _view("orders", "customers", "bom") | _edit("orders"),
    PRODUCTION: {DASH_PRODUCTION, DASH_INVENTORY, DASH_ACTIVITY}
                | _view("production", "bom", "inventory", "purchases", "costing", "market", "reports", "orders")
                | _edit("production"),
    STORE: {DASH_PRODUCTION, DASH_INVENTORY, DASH_ACTIVITY}
           | _view("inventory", "purchases", "production", "bom", "market")
           | _edit("inventory", "purchases") | {"production.issue"},
    ACCOUNTANT: {DASH_SALES, DASH_INVENTORY, DASH_RECEIVABLES, DASH_ACTIVITY}
                | _view("orders", "customers", "billing", "payments", "costing", "market", "audit", "reports", "purchases", "inventory", "bom")
                | _edit("billing", "payments", "costing", "market") | {"audit.approve_adjustment"},
    AUDITOR: _ALL_DASH                                                          # sees everything, changes nothing
             | _view(*MODULES) | {ADMIN_SECURITY_LOG},
}

# Roles whose sales/receivables data is limited to their own territory
SCOPED_ROLES = {SALESMAN}


def has(role, permission):
    return permission in ROLE_PERMISSIONS.get(role, set())


def nav_for(role):
    """Sidebar entries this role may open (built from the same matrix the backend enforces)."""
    items = [("Overview", "dashboard.index", "speedometer2", "Dashboard", None)]
    for key, (title, icon, section, _) in MODULES.items():
        if has(role, f"{key}.view"):
            items.append((section, "modules.module", icon, title, key))
    if has(role, ADMIN_USERS):
        items.append(("Administration", "admin.users", "person-gear", "Users & Access", None))
    if has(role, ADMIN_SECURITY_LOG):
        items.append(("Administration", "admin.security_log", "journal-lock", "Security Log", None))
    order = ["Overview", "Sales", "Operations", "Finance", "Control", "Administration"]
    return sorted(items, key=lambda i: order.index(i[0]))


def capabilities(role, module):
    """Human-readable list of what this role will be able to do in a module."""
    caps = []
    if has(role, f"{module}.view"): caps.append("View")
    if has(role, f"{module}.edit"): caps.append("Create & edit")
    if module == "orders" and has(role, "orders.verify"): caps.append("Verify / cancel")
    if module == "production" and has(role, "production.issue"): caps.append("Issue materials")
    if module == "audit" and has(role, "audit.approve_adjustment"): caps.append("Approve stock adjustments")
    return caps
