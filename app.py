"""BIZORA – Smart Manufacturing Management System (formerly Order-to-Audit) - web application.

Run:   python app.py        then open http://127.0.0.1:5000
"""
from datetime import datetime
from flask import Flask, g, render_template, redirect, url_for, session, request

from config import Config
from services import db, security, permissions, auth_service, transactions, market, assistant
from services.formatting import inr, nice_date


def use_business_timezone():
    """Order, invoice and audit times are the factory's local time. Cloud servers (Render) run on UTC, so the process
    clock is set to the business time zone (BIZORA_TZ, default Asia/Kolkata). On Windows the PC clock is used as it is."""
    import os, time
    os.environ["TZ"] = os.environ.get("BIZORA_TZ", "Asia/Kolkata")
    if hasattr(time, "tzset"):
        time.tzset()


use_business_timezone()


def create_app(config_overrides=None):
    app = Flask(__name__)
    app.config.from_object(Config)
    if config_overrides:
        app.config.update(config_overrides)

    # Create the two auth tables (existing tables are never altered) and seed hashed demo credentials.
    con = db.open_auth_write(app.config["DATABASE"])
    seeded = auth_service.init(con, app.config["DEMO_PASSWORD"])
    transactions.init(con)          # Phase 4: production_workflow + app_audit_trail (new tables only)
    assistant.init(con)             # Phase 8: assistant_conversations + assistant_messages (new tables only)
    con.close()
    market.init(app.config["DATABASE"])   # Phase 5: market price tables + views from live_prices.py (new objects only)
    app.config["SEEDED_ACCOUNTS"] = seeded

    app.teardown_appcontext(db.close)
    app.after_request(security.security_headers)

    @app.before_request
    def before():
        security.check_csrf()
        security.load_user()

    @app.context_processor
    def inject():
        u = g.get("user")
        company = db.read_only().execute("SELECT company_name FROM company").fetchone()
        return dict(user=u, nav=permissions.nav_for(u["role"]) if u else [], has_perm=lambda p: bool(u) and permissions.has(u["role"], p),
                    csrf_token=security.csrf_token, company=company[0] if company else "", now=datetime.now(),
                    modules=permissions.MODULES)

    app.jinja_env.filters["inr"] = inr
    app.jinja_env.filters["d"] = nice_date

    from routes import auth, dashboard, modules, admin
    from routes import customers, suppliers, products, orders, purchases, production, inventory, billing, payments
    from routes import costing, market as market_routes, livefeed, audit as audit_routes, reports as reports_routes, assistant as assistant_routes, forecast as forecast_routes
    for bp in (auth.bp, dashboard.bp, modules.bp, admin.bp, customers.bp, suppliers.bp, products.bp, orders.bp, purchases.bp,
               production.bp, inventory.bp, billing.bp, payments.bp, costing.bp, market_routes.bp, livefeed.bp,
               audit_routes.bp, reports_routes.bp, assistant_routes.bp, forecast_routes.bp, orders.api_bp):
        app.register_blueprint(bp)

    @app.route("/")
    def home():
        return redirect(url_for("dashboard.index") if g.get("user") else url_for("auth.login"))

    @app.route("/sw.js")
    def service_worker():
        """Service worker for offline order entry - served from the site root so it can control /orders/new."""
        r = app.send_static_file("js/sw.js")
        r.headers["Service-Worker-Allowed"] = "/"
        r.headers["Cache-Control"] = "no-cache"
        return r

    @app.route("/health")
    def health():
        return {"status": "ok"}

    for code, msg in ((400, "The request could not be processed."), (403, "Your role does not have access to this page."),
                      (404, "Page not found."), (405, "That action is not allowed here."), (500, "Something went wrong on the server.")):
        def handler(e, code=code, msg=msg):
            if request.path.startswith("/api/"):
                return {"error": getattr(e, "description", msg) if code == 400 else msg}, code
            return render_template("error.html", code=code, message=getattr(e, "description", None) if code == 400 else msg), code
        app.register_error_handler(code, handler)

    return app


if __name__ == "__main__":
    app = create_app()
    print("\n  BIZORA – Smart Manufacturing Management System  ->  http://127.0.0.1:5000")
    if app.config["SEEDED_ACCOUNTS"]:
        print(f"  Created hashed credentials for {app.config['SEEDED_ACCOUNTS']} demo accounts (password: {Config.DEMO_PASSWORD})")
    print("  Press Ctrl+C to stop.\n")
    app.run(host="127.0.0.1", port=5000, debug=False)
