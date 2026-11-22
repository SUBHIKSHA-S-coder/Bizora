"""Phase 5 costing - read-only calculations from existing records.

Cost per packet for a month =
    actual material + packaging cost of the month's completed batches (issued at moving weighted-average cost)
  + overheads recorded against a run (labour, power/gas: table batch_overheads) - charged to that run's product
  + manufacturing overhead of the month (expenses with cost_type 'Manufacturing overhead'),
    shared between products in proportion to kg produced.

Nothing is estimated: a month without recorded overhead is reported as such, not filled in.
"""
from . import transactions as T

OVERHEAD = "Manufacturing overhead"
EXPENSE_CATEGORIES = {
    "Factory wages": OVERHEAD, "Supervisor salary": OVERHEAD, "Electricity": OVERHEAD, "LPG / Fuel for fryers": OVERHEAD,
    "Factory rent": OVERHEAD, "Machine maintenance": OVERHEAD,
    "Transport / Diesel": "Selling & admin", "Office & admin": "Selling & admin", "Salesman commission": "Selling & admin",
}


def months(con):
    """Months that have completed production, newest first."""
    return [r[0] for r in con.execute("SELECT DISTINCT substr(production_date,1,7) FROM production_batches "
                                      "WHERE actual_output_packets IS NOT NULL ORDER BY 1 DESC")]


def standard_cost_per_packet(con):
    """BOM quantity per packet x current weighted-average rate, per product."""
    rates = T.rm_avg_rates(con)
    out = {}
    for r in con.execute("SELECT h.product_id, l.rm_id, l.qty_per_batch, h.batch_output_packets FROM bom_lines l "
                         "JOIN bom_header h USING(bom_id) WHERE h.is_active=1"):
        out[r[0]] = out.get(r[0], 0) + r[2] * rates.get(r[1], 0) / r[3]
    return {k: round(v, 2) for k, v in out.items()}


def overheads(con, month):
    rows = [dict(r) for r in con.execute("SELECT category, cost_type, SUM(amount) AS amount, COUNT(*) AS entries FROM expenses "
                                         "WHERE month=? GROUP BY category, cost_type ORDER BY cost_type, category", (month,))]
    mfg = round(sum(r["amount"] for r in rows if r["cost_type"] == OVERHEAD), 2)
    other = round(sum(r["amount"] for r in rows if r["cost_type"] != OVERHEAD), 2)
    return rows, mfg, other


def cost_sheet(con, month):
    """Per-product cost sheet for one month (YYYY-MM)."""
    batches = con.execute(
        "SELECT b.product_id, p.product_name, p.net_weight_g, p.selling_rate, COUNT(*) AS batches, SUM(b.actual_output_packets) AS packets, "
        "SUM(b.expected_output_packets) AS expected, SUM(b.wastage_packets) AS wastage, SUM(b.material_cost) AS material, "
        "SUM(b.material_cost * b.wastage_packets * 1.0 / b.expected_output_packets) AS wastage_cost "
        "FROM production_batches b JOIN products p USING(product_id) "
        "WHERE substr(b.production_date,1,7)=? AND b.actual_output_packets IS NOT NULL GROUP BY b.product_id ORDER BY b.product_id",
        (month,)).fetchall()
    _, mfg, other = overheads(con, month)
    total_kg = sum(b["packets"] * b["net_weight_g"] / 1000 for b in batches)
    std = standard_cost_per_packet(con)
    sold = {r[0]: (r[1], r[2]) for r in con.execute(
        "SELECT ii.product_id, SUM(ii.qty_packets), SUM(ii.taxable_value) FROM invoice_items ii JOIN invoices i USING(invoice_no) "
        "WHERE substr(i.invoice_date,1,7)=? GROUP BY ii.product_id", (month,))}
    try:
        run_oh = dict(con.execute("SELECT b.product_id, SUM(o.amount) FROM batch_overheads o JOIN production_batches b USING(batch_no) "
                                  "WHERE substr(b.production_date,1,7)=? AND b.actual_output_packets IS NOT NULL GROUP BY b.product_id", (month,)).fetchall())
    except Exception:
        run_oh = {}
    rows = []
    for b in batches:
        kg = b["packets"] * b["net_weight_g"] / 1000
        mat = b["material"] / b["packets"]
        direct = (run_oh.get(b["product_id"]) or 0) / b["packets"]
        oh = ((mfg * kg / total_kg / b["packets"]) if total_kg and mfg else 0.0) + direct
        cost = mat + oh
        qty_sold, value_sold = sold.get(b["product_id"], (0, 0))
        realised = value_sold / qty_sold if qty_sold else None
        rows.append(dict(
            product_id=b["product_id"], product_name=b["product_name"], batches=b["batches"], packets=b["packets"],
            kg=round(kg, 1), wastage=b["wastage"], yield_pct=round(b["packets"] * 100 / b["expected"], 2),
            material_cost=round(b["material"], 2), wastage_cost=round(b["wastage_cost"] or 0, 2),
            material_per_packet=round(mat, 2), standard_material_per_packet=std.get(b["product_id"]),
            material_variance=round(mat - std.get(b["product_id"], mat), 2),
            overhead_per_packet=round(oh, 2), run_overhead_per_packet=round(direct, 2), cost_per_packet=round(cost, 2),
            selling_rate=b["selling_rate"], margin_per_packet=round(b["selling_rate"] - cost, 2),
            margin_pct=round((b["selling_rate"] - cost) * 100 / b["selling_rate"], 1),
            packets_sold=qty_sold, realised_rate=round(realised, 2) if realised else None,
            gross_margin_on_sales=round((realised - cost) * qty_sold, 2) if realised else None))
    totals = dict(packets=sum(r["packets"] for r in rows), material=round(sum(r["material_cost"] for r in rows), 2),
                  wastage_cost=round(sum(r["wastage_cost"] for r in rows), 2), overhead=mfg, other_expenses=other,
                  run_overheads=round(sum(run_oh.values()), 2),
                  kg=round(total_kg, 1), overhead_per_kg=round(mfg / total_kg, 2) if total_kg and mfg else 0.0,
                  production_cost=round(sum(r["material_cost"] for r in rows) + (mfg if rows else 0) + sum(run_oh.values()), 2),
                  loss_makers=[r["product_name"] for r in rows if r["margin_per_packet"] < 0])
    warnings = []
    if rows and not mfg and not run_oh:
        warnings.append(f"No manufacturing overhead is recorded for {month}. Cost per packet shows material only and is understated "
                        f"until the month's wages, power, fuel and rent are entered.")
    return dict(month=month, rows=rows, totals=totals, warnings=warnings)


def trend(con, product_id, limit=6):
    """Cost per packet over recent months for one product (only months with production)."""
    out = []
    for m in sorted(months(con))[-limit:]:
        sheet = cost_sheet(con, m)
        r = next((x for x in sheet["rows"] if x["product_id"] == product_id), None)
        if r:
            out.append(dict(month=m, material=r["material_per_packet"], overhead=r["overhead_per_packet"], total=r["cost_per_packet"],
                            has_overhead=not sheet["warnings"]))
    return out
