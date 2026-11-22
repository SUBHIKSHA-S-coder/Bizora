"""Load the NIT problem statement section 5 master data into a fresh database, so the benchmark can be rerun.

    python seed_benchmark.py                    # creates benchmark.db (refuses to overwrite)
    python seed_benchmark.py --force            # rebuild it from scratch
    python seed_benchmark.py --db other.db

Then run the app on it:   set OTA_DATABASE=benchmark.db  &&  python app.py      (Linux/macOS: export OTA_DATABASE=...)
Or run the whole scenario automatically:   python run_benchmark.py

Everything below is section 5's data. Values the problem statement does not give are marked ASSUMPTION and
are listed in the README (names, GSTINs, credit terms, reorder levels, HSN code, purchase GST on flour).
The original three-month dataset (order_to_audit.db) is not touched.
"""
import argparse
import os
import sqlite3
import sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA = os.path.join(HERE, "schema.sql")


def month_start(today=None):
    return (today or date.today()).replace(day=1).isoformat()


def seed(path, force=False, today=None):
    if os.path.exists(path):
        if not force:
            raise SystemExit(f"{path} already exists. Use --force to rebuild it.")
        os.remove(path)
    d0 = month_start(today)                    # opening balances on the 1st of the current month
    fy_year = (today or date.today()).year if (today or date.today()).month >= 4 else (today or date.today()).year - 1
    con = sqlite3.connect(path)
    con.executescript(open(SCHEMA, encoding="utf-8").read())
    ins = lambda t, **row: con.execute(f"INSERT INTO {t} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))

    # company - the factory is in Tamil Nadu (section 5). Name/GSTIN/address: ASSUMPTION (dummy)
    ins("company", company_name="Sri Murugan Snacks (NIT Benchmark Demo)", gstin="33AABCS1234F1Z5", address="SIDCO Industrial Estate",
        city="Tiruchirappalli", state="Tamil Nadu", fssai_license="12426999000001", financial_year=f"{fy_year}-{str(fy_year + 1)[2:]}",
        phone="0431-0000000")

    # users and roles (section 3). Demo password comes from config (Demo@2026) when the app starts.
    for uid, un, name, role in (("U01", "admin", "Factory Admin", "Admin"), ("U02", "salesman.a", "Salesman A", "Salesman"),
                                ("U03", "salesman.b", "Salesman B", "Salesman"), ("U04", "supervisor", "Production Supervisor", "Production Supervisor"),
                                ("U05", "auditor", "Accountant / Auditor", "Auditor (read-only)"), ("U06", "owner", "Owner", "Owner")):
        ins("users", user_id=uid, username=un, full_name=name, role=role, is_active=1)
    ins("salesmen", salesman_id="S01", user_id="U02", name="Salesman A", phone="90000 00001", territory="Tamil Nadu", commission_pct=0)
    ins("salesmen", salesman_id="S02", user_id="U03", name="Salesman B", phone="90000 00002", territory="Karnataka", commission_pct=0)

    # customers: Retailer A (Tamil Nadu), Distributor B (Karnataka). GSTIN, credit terms: ASSUMPTION
    ins("customers", customer_id="C001", customer_name="Retailer A", customer_type="Retailer", gstin="33AAACR1111A1Z1", phone="9000000101",
        city="Tiruchirappalli", state="Tamil Nadu", state_code="33", salesman_id="S01", credit_days=15, credit_limit=50000, payment_behaviour="Regular")
    ins("customers", customer_id="C002", customer_name="Distributor B", customer_type="Distributor", gstin="29AAACD2222B1Z2", phone="9000000202",
        city="Bengaluru", state="Karnataka", state_code="29", salesman_id="S02", credit_days=30, credit_limit=100000, payment_behaviour="Regular")

    # supplier of flour: ASSUMPTION
    ins("suppliers", supplier_id="V01", supplier_name="Flour Supplier (Demo)", gstin="33AAACF3333C1Z3", city="Tiruchirappalli", state="Tamil Nadu",
        supplies="Flour", credit_days=15)

    # product master: Murukku 200 g, ₹50 before tax, GST 5%, carton holds 20 packets (section 5). HSN 2106: ASSUMPTION
    ins("products", product_id="P01", product_name="Murukku 200 g", category="Savoury", net_weight_g=200, packets_per_carton=20, mrp=60,
        selling_rate=50, gst_rate=5, hsn_code="2106", shelf_life_days=90, safety_stock=0)

    # raw and packaging materials with section 5 rates. GST on purchases: ASSUMPTION (flour 0%, others as usual)
    materials = [("RM01", "Flour", "Raw Material", "kg", 42, 0, "1102", 50, 60),
                 ("RM02", "Cooking oil", "Raw Material", "litre", 140, 5, "1512", 10, 20),
                 ("RM03", "Salt and spice mix", "Raw Material", "kg", 200, 5, "0910", 2, 5),
                 ("RM04", "200 g pouch", "Packing Material", "pcs", 2.50, 18, "3923", 200, 500),
                 ("RM05", "Carton (holds 20 packets)", "Packing Material", "pcs", 15, 18, "4819", 10, 30)]
    for rid, name, cat, uom, rate, gst, hsn, lvl, rq in materials:
        ins("raw_materials", rm_id=rid, rm_name=name, category=cat, uom=uom, std_rate=rate, gst_rate=gst, hsn_code=hsn,
            default_supplier_id="V01", reorder_level=lvl, reorder_qty=rq, lead_time_days=2)

    # BOM: one batch = 200 packets expected (section 5)
    ins("bom_header", bom_id="BOM-P01", product_id="P01", version="v1", batch_output_packets=200, batch_output_kg=40.0, effective_from=d0, is_active=1)
    for i, (rid, name, cat, uom, *_r) in enumerate(materials, 1):
        q = {"RM01": 40, "RM02": 10, "RM03": 1.2, "RM04": 200, "RM05": 10}[rid]
        ins("bom_lines", bom_line_id=f"BL-P01-{i}", bom_id="BOM-P01", product_id="P01", rm_id=rid, rm_name=name, qty_per_batch=q, uom=uom,
            qty_per_packet=round(q / 200, 6))

    # opening stock (section 5): flour 100 kg @42, oil 30 L, spice 5 kg, pouches 500, cartons 30, Murukku 50 packets
    opening = {"RM01": (100, 42), "RM02": (30, 140), "RM03": (5, 200), "RM04": (500, 2.50), "RM05": (30, 15)}
    for rid, (q, rate) in opening.items():
        ins("opening_stock_raw_material", as_on=d0, rm_id=rid, qty=q, rate=rate, value=round(q * rate, 2))
        ins("raw_material_stock_ledger", txn_date=d0, rm_id=rid, txn_type="OPENING", reference_no=f"OB-{d0[:7]}", qty_in=q, qty_out=0, rate=rate, balance_qty=q)
    ins("opening_stock_finished_goods", as_on=d0, product_id="P01", qty=50)
    ins("finished_goods_stock_ledger", txn_date=d0, product_id="P01", txn_type="OPENING", reference_no=f"OB-{d0[:7]}", qty_in=50, qty_out=0, balance_qty=50)
    con.commit()
    con.close()

    # the application's own tables (workflow, audit trail, credentials, settings ...) + benchmark settings
    sys.path.insert(0, HERE)
    from app import create_app
    create_app({"DATABASE": path})
    con = sqlite3.connect(path)
    for k, v in (("variance_tolerance_pct", "3"), ("distributor_discount_pct", "0")):     # section 4.3 example tolerance; no scheme discount
        con.execute("INSERT OR REPLACE INTO app_settings (key, value, updated_at) VALUES (?,?,datetime('now','localtime'))", (k, v))
    con.commit()
    con.close()
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Seed the NIT section 5 benchmark database")
    ap.add_argument("--db", default=os.path.join(HERE, "benchmark.db"))
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    print("Benchmark database ready:", seed(a.db, a.force))
    print("Logins (password Demo@2026): admin, salesman.a, salesman.b, supervisor, auditor, owner")
