#!/usr/bin/env python3
"""Terminal dashboard: refreshes every few seconds while live_feed.py is writing.
Run in a second terminal:   python live_dashboard.py  [--db order_to_audit.db] [--refresh 3]"""
import argparse, os, sqlite3, time
from datetime import date

def money(x): return f"Rs {x or 0:,.0f}"

def show(con):
    t = date.today().isoformat(); m = t[:7]
    one = lambda sql, *a: con.execute(sql, a).fetchone()
    o = one("SELECT COUNT(*), SUM(CASE WHEN status='Pending Dispatch' THEN 1 ELSE 0 END) FROM sales_orders WHERE order_date=?", t)
    pend = one("SELECT COUNT(*) FROM sales_orders WHERE status='Pending Dispatch'")[0]
    inv = one("SELECT COUNT(*), SUM(taxable_value), SUM(cgst+sgst+igst), SUM(invoice_total) FROM invoices WHERE invoice_date=?", t)
    gst_m = one("SELECT SUM(cgst), SUM(sgst), SUM(igst) FROM invoices WHERE invoice_date LIKE ?", m + "%")
    pb = one("SELECT COUNT(*), SUM(expected_output_packets), SUM(actual_output_packets), SUM(wastage_packets), SUM(wastage_kg) "
             "FROM production_batches WHERE production_date=?", t)
    rec = one("SELECT SUM(amount) FROM customer_payments WHERE receipt_date=?", t)[0]
    out = one("SELECT SUM(balance_due), SUM(CASE WHEN due_date<? THEN balance_due END) FROM invoices WHERE balance_due>0", t)
    low = con.execute("""SELECT r.rm_name, l.balance_qty, r.uom, r.reorder_level FROM raw_material_stock_ledger l
        JOIN raw_materials r USING(rm_id) WHERE l.id IN (SELECT MAX(id) FROM raw_material_stock_ledger GROUP BY rm_id)
        AND l.balance_qty < r.reorder_level""").fetchall()
    fg = con.execute("""SELECT p.product_name, l.balance_qty FROM finished_goods_stock_ledger l JOIN products p USING(product_id)
        WHERE l.id IN (SELECT MAX(id) FROM finished_goods_stock_ledger GROUP BY product_id) ORDER BY product_id""").fetchall()
    feed = con.execute("SELECT event_time, module, event_type, reference_no, message FROM event_log ORDER BY id DESC LIMIT 10").fetchall()

    os.system("cls" if os.name == "nt" else "clear")
    print(f"ORDER-TO-AUDIT  |  LIVE DASHBOARD  |  {time.strftime('%d-%b-%Y %H:%M:%S')}")
    print("=" * 100)
    print(f"Orders today        : {o[0]}   (pending dispatch today: {o[1] or 0}, total backlog: {pend})")
    print(f"Invoiced today      : {inv[0]} invoices, taxable {money(inv[1])}, GST {money(inv[2])}, total {money(inv[3])}")
    print(f"GST this month      : CGST {money(gst_m[0])} + SGST {money(gst_m[1])} + IGST {money(gst_m[2])}")
    yld = (pb[2] / pb[1] * 100) if pb[1] else 0
    print(f"Production today    : {pb[0]} batches, {pb[2] or 0} of {pb[1] or 0} packets (yield {yld:.1f}%), "
          f"wastage {pb[3] or 0} pkts / {pb[4] or 0:.1f} kg")
    print(f"Collections today   : {money(rec)}")
    print(f"Customer outstanding: {money(out[0])}   (overdue {money(out[1])})")
    print("-" * 100)
    print("Finished goods stock: " + " | ".join(f"{n}: {q}" for n, q in fg))
    print("Below reorder level : " + (", ".join(f"{n} {q:,.1f} {u}" for n, q, u, _ in low) if low else "none"))
    print("-" * 100)
    print("Latest activity:")
    for e in feed:
        print(f"  {e[0][11:]}  {e[1]:<10} {e[2]:<18} {e[3]:<16} {e[4][:60]}")

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--db", default="order_to_audit.db"); ap.add_argument("--refresh", type=float, default=3)
    a = ap.parse_args()
    try:
        while True:
            con = sqlite3.connect(a.db); show(con); con.close(); time.sleep(a.refresh)
    except KeyboardInterrupt:
        pass
