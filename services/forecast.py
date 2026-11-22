"""BIZORA Phase 9 - demand forecasting and inventory prediction, tested before it is shown.

Data      weekly demand = packets ordered per product (sales orders, cancelled orders excluded), in complete weeks.
          A trailing run of 2+ weeks with no orders at all is treated as "no data recorded" (the dataset ended),
          not as zero sales.
Models    naive (last week), 4-week moving average, linear trend (least squares), Holt's linear exponential smoothing.
Test      hold-out: each model is trained on all weeks except the last 4 and asked to predict those 4 weeks.
          WAPE = sum|actual - predicted| / sum(actual). Accuracy = 100% - WAPE. The model with the lowest WAPE is used
          for that product - and the comparison with the naive baseline is always reported.
Forecast  the chosen model is refitted on every complete week and predicts the next 4 weeks. The 80% range comes from the
          hold-out errors (+/- 1.28 x RMSE, widening with the horizon), never below zero.
Inventory forecast packets x BOM quantity per packet = material usage per day; plus material still needed for the
          current order backlog (production plan); compared with stock + quantity on order -> days of cover,
          expected run-out date and the date to order by (run-out - supplier lead time).
Nothing here writes to the database.
"""
import math
from datetime import date, timedelta

from . import transactions as T

HORIZON = 4          # weeks forecast
TEST_WEEKS = 4       # weeks held out to test the models
MIN_TRAIN = 6        # weeks needed before a model is trusted
Z80 = 1.2816


# ============================================================================== data
def weekly_demand(con, product_id=None):
    """Returns dict(start, weeks=[(week_start, week_end)], series={pid: [packets per week]}, last_data, gap_note)."""
    rows = con.execute("SELECT o.order_date, i.product_id, SUM(i.qty_packets) FROM sales_order_items i JOIN sales_orders o USING(order_no) "
                       "WHERE o.status <> 'Cancelled' GROUP BY o.order_date, i.product_id ORDER BY o.order_date").fetchall()
    products = [r[0] for r in con.execute("SELECT product_id FROM products ORDER BY product_id")]
    if not rows:
        return dict(start=None, weeks=[], series={p: [] for p in products}, last_data=None, gap_note=None)
    first = date.fromisoformat(rows[0][0])
    per_day = {}
    for d, pid, q in rows:
        per_day.setdefault(date.fromisoformat(d), {})[pid] = per_day.get(date.fromisoformat(d), {}).get(pid, 0) + q
    days = sorted(per_day)
    # the dataset can stop and restart (e.g. demo orders entered today after weeks without data): cut at the first gap of 14+ days
    last, gap_note = days[0], None
    for d in days[1:]:
        if (d - last).days > 14:
            gap_note = (f"No orders are recorded between {last + timedelta(days=1):%d-%b-%Y} and {d - timedelta(days=1):%d-%b-%Y}. "
                        "That gap is treated as missing data, not as zero sales, so the forecast uses the data up to "
                        f"{last:%d-%b-%Y}.")
            break
        last = d
    n_full = ((last - first).days + 1) // 7                      # complete weeks only
    weeks = [(first + timedelta(days=7 * k), first + timedelta(days=7 * k + 6)) for k in range(n_full)]
    series = {p: [0] * n_full for p in products}
    for d, q_by in per_day.items():
        k = (d - first).days // 7
        if 0 <= k < n_full and d <= last:
            for pid, q in q_by.items():
                series.setdefault(pid, [0] * n_full)[k] += q
    return dict(start=first, weeks=weeks, series=series, last_data=last, gap_note=gap_note)


# ============================================================================== models
def m_naive(y, h):
    return [float(y[-1])] * h


def m_ma4(y, h):
    w = y[-4:]
    return [sum(w) / len(w)] * h


def m_linear(y, h):
    n = len(y)
    xs = list(range(n))
    mx, my = sum(xs) / n, sum(y) / n
    sxx = sum((x - mx) ** 2 for x in xs) or 1
    b = sum((x - mx) * (v - my) for x, v in zip(xs, y)) / sxx
    a = my - b * mx
    return [max(a + b * (n + i), 0.0) for i in range(h)]


def _holt(y, alpha, beta):
    level, trend = float(y[0]), float(y[1] - y[0]) if len(y) > 1 else 0.0
    sse = 0.0
    for v in y[1:]:
        pred = level + trend
        sse += (v - pred) ** 2
        new_level = alpha * v + (1 - alpha) * (level + trend)
        trend = beta * (new_level - level) + (1 - beta) * trend
        level = new_level
    return level, trend, sse


def m_holt(y, h):
    best = None
    for a in (0.2, 0.4, 0.6, 0.8):
        for b in (0.05, 0.2, 0.4):
            level, trend, sse = _holt(y, a, b)
            if best is None or sse < best[2]:
                best = (level, trend, sse)
    level, trend, _ = best
    return [max(level + trend * (i + 1), 0.0) for i in range(h)]


MODELS = {"naive": ("Last week repeated (naive)", m_naive), "ma4": ("4-week moving average", m_ma4),
          "linear": ("Linear trend", m_linear), "holt": ("Holt's exponential smoothing", m_holt)}


def wape(actual, pred):
    s = sum(actual)
    return sum(abs(a - p) for a, p in zip(actual, pred)) / s * 100 if s else None


# ============================================================================== test + forecast per product
def product_forecast(y, weeks):
    """Hold-out test of every model, then the chosen model's forecast with an 80% range."""
    n = len(y)
    if n < MIN_TRAIN + TEST_WEEKS:
        return dict(ok=False, reason=f"Only {n} complete weeks of data - at least {MIN_TRAIN + TEST_WEEKS} are needed to test a forecast.")
    train, test = y[:-TEST_WEEKS], y[-TEST_WEEKS:]
    tested = {}
    for key, (name, fn) in MODELS.items():
        pred = fn(train, TEST_WEEKS)
        tested[key] = dict(name=name, pred=[round(p, 1) for p in pred], wape=round(wape(test, pred), 1) if wape(test, pred) is not None else None)
    usable = {k: v for k, v in tested.items() if v["wape"] is not None}
    if not usable:
        return dict(ok=False, reason="No demand in the test weeks, so accuracy cannot be measured.")
    best = min(usable, key=lambda k: usable[k]["wape"])
    errs = [a - p for a, p in zip(test, tested[best]["pred"])]
    rmse = math.sqrt(sum(e * e for e in errs) / len(errs))
    point = MODELS[best][1](y, HORIZON)
    lo, hi = [], []
    for i, p in enumerate(point):
        half = max(Z80 * rmse * math.sqrt(1 + i * 0.25), 0.10 * p)
        lo.append(max(p - half, 0.0)); hi.append(p + half)
    last_end = weeks[-1][1]
    fweeks = [(last_end + timedelta(days=1 + 7 * i), last_end + timedelta(days=7 + 7 * i)) for i in range(HORIZON)]
    acc = max(0.0, 100 - usable[best]["wape"])
    return dict(ok=True, model=best, model_name=MODELS[best][0], tested=tested, test_actual=test, test_weeks=weeks[-TEST_WEEKS:],
                train_weeks=(weeks[0][0], weeks[-TEST_WEEKS - 1][1]), accuracy=round(acc, 1), wape=usable[best]["wape"],
                naive_wape=tested["naive"]["wape"], rmse=round(rmse, 1),
                point=[round(p) for p in point], low=[round(v) for v in lo], high=[round(v) for v in hi], weeks=fweeks,
                total=round(sum(point)), total_low=round(sum(lo)), total_high=round(sum(hi)),
                recent=sum(y[-HORIZON:]), trend_pct=round((sum(point) - sum(y[-HORIZON:])) * 100 / sum(y[-HORIZON:]), 1) if sum(y[-HORIZON:]) else None)


def demand_forecast(con, product_ids=None):
    data = weekly_demand(con)
    prods = {r[0]: dict(name=r[1], rate=r[2], batch=r[3]) for r in con.execute(
        "SELECT p.product_id, p.product_name, p.selling_rate, h.batch_output_packets FROM products p "
        "LEFT JOIN bom_header h ON h.product_id=p.product_id AND h.is_active=1 ORDER BY p.product_id")}
    out = {}
    for pid in (product_ids or prods):
        f = product_forecast(data["series"].get(pid, []), data["weeks"])
        f.update(product_id=pid, product_name=prods[pid]["name"], rate=prods[pid]["rate"], batch=prods[pid]["batch"], history=data["series"].get(pid, []))
        out[pid] = f
    ok = [f for f in out.values() if f["ok"]]
    total = None
    if ok:
        act = [sum(f["test_actual"][i] for f in ok) for i in range(TEST_WEEKS)]
        pred = [sum(f["tested"][f["model"]]["pred"][i] for f in ok) for i in range(TEST_WEEKS)]
        w = wape(act, pred)
        total = dict(point=[sum(f["point"][i] for f in ok) for i in range(HORIZON)], low=[sum(f["low"][i] for f in ok) for i in range(HORIZON)],
                     high=[sum(f["high"][i] for f in ok) for i in range(HORIZON)], value=round(sum(f["total"] * f["rate"] for f in ok)),
                     value_low=round(sum(f["total_low"] * f["rate"] for f in ok)), value_high=round(sum(f["total_high"] * f["rate"] for f in ok)),
                     history=[sum(out[p]["history"][i] for p in out if out[p]["history"]) for i in range(len(data["weeks"]))],
                     test_actual=act, test_pred=[round(p) for p in pred], accuracy=round(max(0, 100 - w), 1) if w is not None else None)
    return dict(data=data, products=out, total=total)


# ============================================================================== inventory prediction
def inventory_forecast(con, today=None, product_ids=None):
    """Material run-out prediction from the demand forecast (low / expected / high) and the current order backlog."""
    today = today or date.today()
    fc = demand_forecast(con)
    ok = {pid: f for pid, f in fc["products"].items() if f["ok"]}
    days = HORIZON * 7
    bom = con.execute("SELECT h.product_id, l.rm_id, l.qty_per_packet FROM bom_lines l JOIN bom_header h ON h.bom_id=l.bom_id WHERE h.is_active=1").fetchall()
    backlog = {p["product_id"]: p["net_requirement"] for p in T.production_plan(con)}
    use = {}
    for pid, rm, qpp in bom:
        f = ok.get(pid)
        u = use.setdefault(rm, dict(expected=0.0, low=0.0, high=0.0, backlog=0.0, products=set()))
        u["backlog"] += backlog.get(pid, 0) * qpp
        if f:
            u["expected"] += f["total"] * qpp / days; u["low"] += f["total_low"] * qpp / days; u["high"] += f["total_high"] * qpp / days
        if f or backlog.get(pid):
            u["products"].add(f["product_name"] if f else pid)
    bal = T.rm_balances(con)
    on_order = dict(con.execute("SELECT i.rm_id, SUM(i.ordered_qty) FROM purchase_order_items i JOIN purchase_orders p USING(po_no) "
                                "WHERE p.status='Ordered' GROUP BY i.rm_id").fetchall())
    rows = []
    for m in con.execute("SELECT rm_id, rm_name, uom, reorder_level, reorder_qty, lead_time_days FROM raw_materials ORDER BY rm_id"):
        u = use.get(m["rm_id"])
        if not u:
            continue
        avail = bal.get(m["rm_id"], 0) + (on_order.get(m["rm_id"]) or 0)
        free = avail - u["backlog"]

        def cover(rate):
            if free <= 0:
                return 0.0
            return free / rate if rate > 0 else None
        exp, worst, best = cover(u["expected"]), cover(u["high"]), cover(u["low"])
        runout = today + timedelta(days=int(exp)) if exp is not None else None
        order_by = max(runout - timedelta(days=m["lead_time_days"] or 0), today) if runout else None
        need_h = u["backlog"] + u["expected"] * days + m["reorder_level"] - avail
        rows.append(dict(rm_id=m["rm_id"], rm_name=m["rm_name"], uom=m["uom"], stock=round(bal.get(m["rm_id"], 0), 3), on_order=round(on_order.get(m["rm_id"]) or 0, 3),
                         backlog_need=round(u["backlog"], 3), daily=round(u["expected"], 3), daily_low=round(u["low"], 3), daily_high=round(u["high"], 3),
                         days_cover=round(exp, 1) if exp is not None else None, days_worst=round(worst, 1) if worst is not None else None,
                         days_best=round(best, 1) if best is not None else None, runout=runout, order_by=order_by, lead=m["lead_time_days"],
                         buy=max(math.ceil(need_h), m["reorder_qty"] or 0) if need_h > 0 else 0,
                         status="SHORT NOW" if free <= 0 else ("ORDER NOW" if order_by and order_by <= today else
                                                               ("ORDER SOON" if order_by and order_by <= today + timedelta(days=7) else "OK"))))
    rank = {"SHORT NOW": 0, "ORDER NOW": 1, "ORDER SOON": 2, "OK": 3}
    rows.sort(key=lambda r: (rank[r["status"]], r["days_cover"] if r["days_cover"] is not None else 1e9))
    return dict(rows=rows, forecast=fc, horizon_days=days, today=today)
