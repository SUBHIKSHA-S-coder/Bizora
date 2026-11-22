"""Salesman workflow at 390x844 (iPhone 12-class): sign in, order in cartons, go offline, queue an order, come back online, auto-sync."""
import os, sys, threading, tempfile, json
ROOT = sys.argv[1]; OUT = sys.argv[2]
sys.path.insert(0, ROOT); os.chdir(ROOT)
from seed_benchmark import seed
from run_benchmark import Runner
from werkzeug.serving import make_server
from playwright.sync_api import sync_playwright

d = tempfile.mkdtemp(); db = os.path.join(d, "m.db"); seed(db, force=True)
r = Runner(db); r.run()
from app import create_app
app = create_app({"DATABASE": db, "SECRET_KEY": "mobile-check"})
srv = make_server("127.0.0.1", 5077, app, threaded=True); threading.Thread(target=srv.serve_forever, daemon=True).start()
B = "http://127.0.0.1:5077"
res = {}
with sync_playwright() as p:
    br = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    ctx = br.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, service_workers="block")
    # this sandbox has no internet: serve the CDN's Bootstrap from a local copy of the same version family
    MK = "/usr/local/lib/python3.13/dist-packages/mkdocs/themes/mkdocs/"
    def cdn(route):
        u = route.request.url
        if u.endswith("bootstrap.min.css"): return route.fulfill(path=MK + "css/bootstrap.min.css", content_type="text/css")
        if u.endswith("bootstrap.bundle.min.js"): return route.fulfill(path=MK + "js/bootstrap.bundle.min.js", content_type="application/javascript")
        return route.fulfill(body="", content_type="text/css")
    for c in (ctx,): c.route("https://cdn.jsdelivr.net/**", cdn); c.route("https://fonts.googleapis.com/**", cdn)
    pg = ctx.new_page(); errs = []; pg.on("requestfailed", lambda q: errs.append(q.url + " " + (q.failure or "")))
    pg.goto(B + "/login"); pg.screenshot(path=f"{OUT}/m1_login.png")
    pg.fill("input[name=username]", "salesman.a"); pg.fill("input[name=password]", "Demo@2026"); pg.press("input[name=password]", "Enter"); pg.wait_for_url("**/dashboard")
    pg.goto(B + "/orders/new"); pg.wait_for_load_state("networkidle")
    res["horizontal_scroll"] = pg.evaluate("document.documentElement.scrollWidth > window.innerWidth")
    opts = pg.eval_on_selector_all("select[name=customer_id] option", "o => o.map(x => x.textContent.trim())")
    res["customers_offered"] = opts
    pg.select_option("select[name=customer_id]", "C001")
    pg.select_option(".oline .unit", "cartons")
    for _ in range(3): pg.click(".oline .step[data-d='1']")
    res["total_after_3_cartons"] = pg.text_content("#order-total")
    pg.screenshot(path=f"{OUT}/m2_order_form.png", full_page=True)
    pg.click("#send-order"); pg.wait_for_url("**/orders/SO-*")
    res["online_order_url"] = pg.url
    pg.wait_for_timeout(1200); pg.screenshot(path=f"{OUT}/m3_order_placed.png", full_page=True)
    # offline
    pg.goto(B + "/orders/new"); pg.wait_for_load_state("networkidle")
    ctx.set_offline(True)
    pg.select_option("select[name=customer_id]", "C001"); pg.fill(".oline .qty", "40"); pg.select_option(".oline .unit", "packets")
    pg.click("#send-order"); pg.wait_for_selector("#offline-box:not([hidden])")
    res["offline_message"] = pg.text_content("#offline-box")
    res["queued"] = pg.evaluate("JSON.parse(localStorage.getItem('bizora-offline-orders')||'[]').length")
    pg.screenshot(path=f"{OUT}/m4_offline_saved.png", full_page=True)
    ctx.set_offline(False)
    import time
    for _ in range(50):
        if pg.evaluate("JSON.parse(localStorage.getItem('bizora-offline-orders')||'[]').length") == 0: break
        time.sleep(0.2)
    pg.wait_for_selector("#offline-box.good")
    res["sync_message"] = pg.text_content("#offline-box")
    pg.screenshot(path=f"{OUT}/m5_synced.png", full_page=True)
    pg.goto(B + "/orders/SO-00004"); pg.wait_for_timeout(1200); pg.screenshot(path=f"{OUT}/m7_synced_order.png", full_page=True); pg.goto(B + "/orders/"); pg.wait_for_timeout(1200); pg.screenshot(path=f"{OUT}/m6_my_orders.png", full_page=True)
    res["console_errors"] = errs
    # admin side on desktop for the shortage view
    ctx2 = br.new_context(viewport={"width": 1366, "height": 900}); ctx2.route("https://cdn.jsdelivr.net/**", cdn); ctx2.route("https://fonts.googleapis.com/**", cdn); a = ctx2.new_page()
    a.goto(B + "/login"); a.fill("input[name=username]", "admin"); a.fill("input[name=password]", "Demo@2026"); a.press("input[name=password]", "Enter"); a.wait_for_url("**/dashboard")
    a.goto(B + f"/orders/{r.order_b}"); a.wait_for_timeout(1200); a.screenshot(path=f"{OUT}/d1_shortage.png", full_page=True)
    a.goto(B + f"/production/{r.batch}"); a.wait_for_timeout(1200); a.screenshot(path=f"{OUT}/d2_run_variance_cost.png", full_page=True)
    br.close()
import sqlite3
con = sqlite3.connect(db)
res["orders_C001_mobile"] = con.execute("SELECT o.order_no, i.qty_packets, o.channel FROM sales_orders o JOIN sales_order_items i USING(order_no) WHERE customer_id='C001' ORDER BY order_no").fetchall()
print(json.dumps(res, indent=1, default=str))
srv.shutdown()
