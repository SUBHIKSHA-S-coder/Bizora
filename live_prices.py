#!/usr/bin/env python3
"""
live_prices.py - REAL market reference prices for the Order-to-Audit project
============================================================================
Pulls daily wholesale (mandi) prices published by AGMARKNET through the
Government of India Open Data API (data.gov.in), stores every dated record in
`market_prices`, matches source commodities to the BOM raw materials, and feeds
the latest reference rate (with its date and source) into costing.

IMPORTANT - what these prices are and are not
  * Agmarknet prices are MARKET REFERENCE prices (wholesale mandi rates, Rs/quintal).
    They are NOT the price the factory actually paid.
  * Actual supplier rates come from genuine purchase invoices and are stored
    separately in `actual_purchase_rates` (import with --import-actuals).
  * Costing priority per raw material:  ACTUAL invoice rate  >  MARKET_REFERENCE  >  MISSING
  * Ingredients with no valid source match (e.g. packing material, salt-spice mix,
    sunflower oil) are recorded as MISSING. No price is ever invented.

Setup (API key stays on your machine - never put it in code or chat)
  Linux/macOS:  export DATA_GOV_IN_API_KEY="your-key"
  Windows:      setx DATA_GOV_IN_API_KEY "your-key"     (then open a new terminal)

Commands
  python live_prices.py --probe                 # check the API: prints field names + 3 sample rows
  python live_prices.py --list-commodities      # commodity names reported in Tamil Nadu (to verify mapping)
  python live_prices.py --fetch                 # fetch today's prices for all mapped ingredients
  python live_prices.py --fetch --watch 3600    # keep fetching every hour (real-time mode)
  python live_prices.py --from-csv file.csv     # import an Agmarknet CSV you downloaded manually
  python live_prices.py --import-actuals inv.csv  # record genuine supplier invoice rates
  python live_prices.py --status                # coverage report: which ingredients have a price
  python live_prices.py --export                # write CSV + Excel exports to ./exports/

Options: --db, --state "Tamil Nadu", --national-fallback, --resource-id, --max-age-days 7
Standard library only (Excel export uses openpyxl if installed; CSV always works).
"""
import argparse, csv, json, os, re, sqlite3, statistics, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import date, datetime, timedelta

API_BASE = "https://api.data.gov.in/resource/"
# Agmarknet "Current Daily Price of Various Commodities from Various Markets (Mandi)".
# data.gov.in sometimes re-publishes this under a new resource. If --probe fails, open the
# dataset page on data.gov.in, copy the resource ID from its API tab, and pass --resource-id
# (or set DATA_GOV_IN_RESOURCE_ID).
DEFAULT_RESOURCE_ID = "9ef84268-d588-465a-a308-a864a43d0070"
SOURCE_NAME = "AGMARKNET via data.gov.in (Open Government Data License - India)"

# ---------------------------------------------------------------------------
# Default mapping of BOM raw materials -> Agmarknet commodity names.
#   EXACT  : same item as the BOM ingredient
#   PROXY  : closest traded raw form (e.g. Rice for Rice Flour). Used in costing ONLY
#            with --allow-proxy, and always labelled PROXY.
#   NONE   : no valid Agmarknet equivalent -> always MISSING
# Commodity names are candidates separated by "|"; verify them with --list-commodities
# and edit the commodity_mapping table (or commodity_mapping.csv) if your state uses others.
# ---------------------------------------------------------------------------
DEFAULT_MAPPING = [
    # rm_id, candidates, variety_contains, match_type, note
    ("RM01", "Rice", "", "PROXY", "Agmarknet trades rice grain, not rice flour; milling cost not included"),
    ("RM02", "Bengal Gram Dal (Chana Dal)|Bengal Gram(Gram)(Whole)", "", "PROXY", "Besan is milled chana dal; milling cost not included"),
    ("RM03", "", "", "NONE", "Refined sunflower oil is not an Agmarknet mandi commodity (only sunflower seed)"),
    ("RM04", "", "", "NONE", "Proprietary salt & spice blend - no market series"),
    ("RM05", "Potato", "", "EXACT", ""),
    ("RM06", "Banana - Green|Banana", "Nendran", "EXACT", "Raw (green) banana; Nendran variety preferred if reported"),
    ("RM07", "Sugar", "", "EXACT", "Reported in few markets; often MISSING"),
    ("RM08", "Ghee", "", "EXACT", "Reported in few markets; often MISSING"),
    ("RM09", "Groundnut|Groundnut (Split)|Groundnut pods (raw)", "", "PROXY", "Mandi groundnut is often pods/in-shell, BOM uses kernels"),
    ("RM10", "Dry Chillies", "", "PROXY", "Whole dry chilli; BOM uses chilli powder (grinding not included)"),
    ("RM11", "", "", "NONE", "Packing material - not an agricultural commodity"),
    ("RM12", "", "", "NONE", "Packing material - not an agricultural commodity"),
    ("RM13", "", "", "NONE", "Packing material - not an agricultural commodity"),
    ("RM14", "", "", "NONE", "Packing material - not an agricultural commodity"),
    ("RM15", "", "", "NONE", "Packing material - not an agricultural commodity"),
    ("RM16", "Fried Gram|Bengal Gram Dal (Chana Dal)", "", "PROXY", "Fried gram is roasted chana; roasting cost not included"),
]

UOM_FROM_QUINTAL = {"kg": 100.0}  # Agmarknet prices are Rs per quintal (100 kg)

# ===========================================================================
# Database
# ===========================================================================
SCHEMA = """
CREATE TABLE IF NOT EXISTS market_prices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    resource_id TEXT,
    fetched_at TEXT NOT NULL,
    arrival_date DATE NOT NULL,
    state TEXT, district TEXT, market TEXT,
    commodity TEXT NOT NULL, variety TEXT, grade TEXT,
    min_price REAL, max_price REAL, modal_price REAL,
    price_unit TEXT DEFAULT 'Rs/Quintal',
    UNIQUE (arrival_date, state, district, market, commodity, variety, grade)
);
CREATE INDEX IF NOT EXISTS ix_mp_commodity_date ON market_prices (commodity, arrival_date);

CREATE TABLE IF NOT EXISTS commodity_mapping (
    rm_id TEXT PRIMARY KEY REFERENCES raw_materials(rm_id),
    source_commodities TEXT,          -- candidates separated by |
    variety_contains TEXT,
    match_type TEXT CHECK (match_type IN ('EXACT','PROXY','NONE')),
    note TEXT
);

-- One row per raw material per pricing run. status: AVAILABLE | MISSING
CREATE TABLE IF NOT EXISTS rm_reference_prices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    computed_at TEXT NOT NULL,
    rm_id TEXT NOT NULL REFERENCES raw_materials(rm_id),
    status TEXT NOT NULL,
    match_type TEXT,
    source TEXT,
    source_commodity TEXT,
    scope TEXT,                       -- e.g. 'Tamil Nadu' or 'All India'
    price_date DATE,                  -- arrival_date of the prices used
    n_markets INTEGER,
    modal_rs_per_quintal REAL,        -- median of market modal prices
    min_rs_per_quintal REAL, max_rs_per_quintal REAL,
    ref_rate_per_uom REAL,            -- converted to the BOM unit (Rs/kg)
    uom TEXT,
    remarks TEXT
);

-- Genuine supplier invoice rates (only real invoices - import with --import-actuals)
CREATE TABLE IF NOT EXISTS actual_purchase_rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rm_id TEXT NOT NULL REFERENCES raw_materials(rm_id),
    invoice_date DATE NOT NULL,
    supplier_name TEXT, supplier_invoice_no TEXT NOT NULL,
    qty REAL, uom TEXT, rate_per_uom REAL NOT NULL, gst_rate REAL,
    document_ref TEXT,               -- file name / scan reference of the invoice
    recorded_at TEXT,
    UNIQUE (rm_id, supplier_invoice_no)
);

DROP VIEW IF EXISTS v_rm_cost_basis;
CREATE VIEW v_rm_cost_basis AS
WITH latest_ref AS (
    SELECT r.* FROM rm_reference_prices r
    WHERE r.id = (SELECT MAX(id) FROM rm_reference_prices r2 WHERE r2.rm_id = r.rm_id)
), latest_actual AS (
    SELECT a.* FROM actual_purchase_rates a
    WHERE a.id = (SELECT a2.id FROM actual_purchase_rates a2 WHERE a2.rm_id = a.rm_id
                  ORDER BY a2.invoice_date DESC, a2.id DESC LIMIT 1)
)
SELECT m.rm_id, m.rm_name, m.uom,
       CASE WHEN la.id IS NOT NULL THEN 'ACTUAL_INVOICE'
            WHEN lr.status = 'AVAILABLE' THEN 'MARKET_REFERENCE'
            ELSE 'MISSING' END                                   AS cost_basis,
       COALESCE(la.rate_per_uom, CASE WHEN lr.status='AVAILABLE' THEN lr.ref_rate_per_uom END) AS rate_per_uom,
       CASE WHEN la.id IS NOT NULL THEN la.invoice_date ELSE lr.price_date END              AS price_date,
       CASE WHEN la.id IS NOT NULL THEN 'Supplier invoice ' || la.supplier_invoice_no
            WHEN lr.status='AVAILABLE' THEN lr.source || ' | ' || lr.source_commodity || ' | ' || lr.scope
            ELSE NULL END                                        AS price_source,
       CASE WHEN la.id IS NOT NULL THEN 'EXACT' ELSE lr.match_type END AS match_type,
       lr.remarks                                                AS reference_remarks,
       m.std_rate                                                AS simulated_std_rate
FROM raw_materials m
LEFT JOIN latest_ref lr ON lr.rm_id = m.rm_id
LEFT JOIN latest_actual la ON la.rm_id = m.rm_id;

-- Material cost per packet from real-sourced rates only. Missing ingredients are NOT priced;
-- coverage shows how much of the BOM the real data explains.
DROP VIEW IF EXISTS v_product_reference_cost;
CREATE VIEW v_product_reference_cost AS
SELECT h.product_id, p.product_name, h.batch_output_packets,
       COUNT(*)                                                         AS bom_items,
       SUM(CASE WHEN b.cost_basis <> 'MISSING' THEN 1 ELSE 0 END)       AS priced_items,
       ROUND(SUM(CASE WHEN b.cost_basis <> 'MISSING' THEN l.qty_per_batch * b.rate_per_uom ELSE 0 END)
             / h.batch_output_packets, 2)                               AS real_priced_cost_per_packet,
       ROUND(SUM(CASE WHEN b.cost_basis <> 'MISSING' THEN l.qty_per_batch * m.std_rate ELSE 0 END)
             * 100.0 / SUM(l.qty_per_batch * m.std_rate), 1)            AS coverage_pct_of_material_value,
       GROUP_CONCAT(CASE WHEN b.cost_basis = 'MISSING' THEN m.rm_name END, ', ') AS missing_ingredients,
       GROUP_CONCAT(CASE WHEN b.match_type = 'PROXY' AND b.cost_basis <> 'MISSING' THEN m.rm_name END, ', ') AS proxy_priced_ingredients,
       MIN(CASE WHEN b.cost_basis <> 'MISSING' THEN b.price_date END)  AS oldest_price_date,
       MAX(CASE WHEN b.cost_basis <> 'MISSING' THEN b.price_date END)  AS newest_price_date
FROM bom_header h
JOIN products p ON p.product_id = h.product_id
JOIN bom_lines l ON l.bom_id = h.bom_id
JOIN raw_materials m ON m.rm_id = l.rm_id
JOIN v_rm_cost_basis b ON b.rm_id = l.rm_id
WHERE h.is_active = 1
GROUP BY h.product_id;
"""


def connect(db):
    if not os.path.exists(db):
        sys.exit(f"Database not found: {db}  (run from the project folder or pass --db)")
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    if con.execute("SELECT COUNT(*) FROM commodity_mapping").fetchone()[0] == 0:
        con.executemany("INSERT INTO commodity_mapping VALUES (?,?,?,?,?)", DEFAULT_MAPPING)
    con.commit()
    return con


# ===========================================================================
# Parsing (works for API JSON records and Agmarknet CSV downloads)
# ===========================================================================
def _norm_key(k):
    k = re.sub(r"[^a-z]", "", str(k).lower())
    if "modal" in k: return "modal_price"
    if "min" in k and "price" in k: return "min_price"
    if "max" in k and "price" in k: return "max_price"
    if ("arrival" in k and "date" in k) or k in ("pricedate", "reporteddate", "date"): return "arrival_date"
    for f in ("commodity", "variety", "grade", "district", "market", "state"):
        if k.startswith(f) or k == f + "name": return f
    return None


def parse_date(v):
    v = str(v).strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d-%b-%Y", "%d %b %Y", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(v[:19] if "T" in v else v, fmt).date()
        except ValueError:
            pass
    return None


def parse_price(v):
    try:
        x = float(str(v).replace(",", "").strip())
        return x if x > 0 else None
    except (TypeError, ValueError):
        return None


def normalise(raw):
    """Map a raw source row to our columns. Returns None if essential fields are absent."""
    r = {}
    for k, v in raw.items():
        nk = _norm_key(k)
        if nk and nk not in r:
            r[nk] = v
    d = parse_date(r.get("arrival_date", ""))
    modal = parse_price(r.get("modal_price"))
    if not d or not r.get("commodity") or modal is None:
        return None
    return dict(arrival_date=d.isoformat(), state=str(r.get("state", "")).strip(), district=str(r.get("district", "")).strip(),
                market=str(r.get("market", "")).strip(), commodity=str(r["commodity"]).strip(),
                variety=str(r.get("variety", "")).strip(), grade=str(r.get("grade", "")).strip(),
                min_price=parse_price(r.get("min_price")), max_price=parse_price(r.get("max_price")), modal_price=modal)


def store(con, rows, resource_id):
    now = datetime.now().isoformat(timespec="seconds")
    n_new = 0
    for r in rows:
        cur = con.execute("""INSERT OR IGNORE INTO market_prices (source, resource_id, fetched_at, arrival_date, state,
                district, market, commodity, variety, grade, min_price, max_price, modal_price)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                          (SOURCE_NAME, resource_id, now, r["arrival_date"], r["state"], r["district"], r["market"],
                           r["commodity"], r["variety"], r["grade"], r["min_price"], r["max_price"], r["modal_price"]))
        n_new += cur.rowcount
    con.commit()
    return n_new


# ===========================================================================
# data.gov.in API client
# ===========================================================================
class Api:
    # data.gov.in has used several filter-key spellings over time; we try each and remember the one that works.
    FILTER_STYLES = ["{f}.keyword", "{f}", "{F}"]

    def __init__(self, key, resource_id):
        if not key:
            sys.exit("Set the DATA_GOV_IN_API_KEY environment variable first (see the top of this file).")
        self.key, self.resource_id, self.style = key, resource_id, None

    def get(self, filters=None, limit=500, offset=0, style=None):
        params = {"api-key": self.key, "format": "json", "limit": limit, "offset": offset}
        for f, v in (filters or {}).items():
            k = (style or "{f}").format(f=f, F=f.capitalize())
            params[f"filters[{k}]"] = v
        url = API_BASE + self.resource_id + "?" + urllib.parse.urlencode(params)
        for attempt in range(4):
            try:
                with urllib.request.urlopen(url, timeout=60) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                if isinstance(data, dict) and data.get("status") == "error":
                    raise RuntimeError(data.get("message", "API error"))
                return data
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    sys.exit(f"API rejected the key (HTTP {e.code}). Check DATA_GOV_IN_API_KEY.")
                if attempt == 3: raise
            except (urllib.error.URLError, TimeoutError):
                if attempt == 3: raise
            time.sleep(2 ** attempt)

    def fetch_all(self, filters, max_records=5000):
        styles = [self.style] if self.style else self.FILTER_STYLES
        for st in styles:
            out, offset = [], 0
            while offset < max_records:
                data = self.get(filters, limit=500, offset=offset, style=st)
                recs = data.get("records", []) if isinstance(data, dict) else []
                out.extend(recs)
                total = int(data.get("total", len(out)) or 0) if isinstance(data, dict) else 0
                if len(recs) < 500 or len(out) >= total:
                    break
                offset += 500
                time.sleep(0.3)
            # The API may silently ignore a filter key it does not know and return unfiltered rows,
            # so keep only rows that really match the requested state/commodity.
            matched = []
            for rec in out:
                n = normalise(rec)
                if n and all(n.get(f, "").lower() == str(v).lower() for f, v in filters.items()):
                    matched.append(rec)
            if matched:
                self.style = st
                return matched
        return []


# ===========================================================================
# Reference-price computation
# ===========================================================================
def compute_reference(con, state, national_fallback, allow_proxy, as_of=None):
    """For every raw material, take the latest arrival date with matching records and store the
    median of market modal prices as its reference rate. Never estimates missing prices."""
    now = datetime.now().isoformat(timespec="seconds")
    rms = {r["rm_id"]: r for r in con.execute("SELECT * FROM raw_materials")}
    results = []
    for mp in con.execute("SELECT * FROM commodity_mapping ORDER BY rm_id"):
        rm = rms.get(mp["rm_id"])
        if rm is None:
            continue
        base = dict(computed_at=now, rm_id=rm["rm_id"], match_type=mp["match_type"], uom=rm["uom"])
        cands = [c.strip() for c in (mp["source_commodities"] or "").split("|") if c.strip()]
        if mp["match_type"] == "NONE" or not cands:
            results.append({**base, "status": "MISSING", "remarks": "No valid Agmarknet equivalent. " + (mp["note"] or "")})
            continue
        if mp["match_type"] == "PROXY" and not allow_proxy:
            results.append({**base, "status": "MISSING",
                            "remarks": f"Only a PROXY match exists ({' / '.join(cands)}); run with --allow-proxy to use it. {mp['note'] or ''}"})
            continue
        if rm["uom"] not in UOM_FROM_QUINTAL:
            results.append({**base, "status": "MISSING", "remarks": f"Cannot convert Rs/quintal to {rm['uom']}"})
            continue
        found = None
        scopes = [(state, "state = ?", [state])] + ([("All India", "1=1", [])] if national_fallback else [])
        for comm in cands:
            for scope_name, where, args in scopes:
                date_sql = f"SELECT MAX(arrival_date) FROM market_prices WHERE commodity = ? COLLATE NOCASE AND {where}"
                dargs = [comm] + args
                if as_of:
                    date_sql += " AND arrival_date <= ?"; dargs.append(as_of)
                d = con.execute(date_sql, dargs).fetchone()[0]
                if not d:
                    continue
                rows = con.execute(f"SELECT * FROM market_prices WHERE commodity = ? COLLATE NOCASE AND {where} AND arrival_date = ?",
                                   [comm] + args + [d]).fetchall()
                variety_note = ""
                if mp["variety_contains"]:
                    vrows = [r for r in rows if mp["variety_contains"].lower() in (r["variety"] or "").lower()]
                    if vrows:
                        rows = vrows
                    else:
                        variety_note = f"Variety '{mp['variety_contains']}' not reported; all varieties used. "
                found = (comm, scope_name, d, rows, variety_note)
                break
            if found:
                break
        if not found:
            results.append({**base, "status": "MISSING",
                            "remarks": f"No records yet for {' / '.join(cands)} in {state}"
                                       + (" or India" if national_fallback else "") + ". Run --fetch."})
            continue
        comm, scope_name, d, rows, variety_note = found
        modals = [r["modal_price"] for r in rows]
        med = statistics.median(modals)
        age = (date.today() - date.fromisoformat(d)).days
        results.append({**base, "status": "AVAILABLE", "source": SOURCE_NAME, "source_commodity": comm, "scope": scope_name,
                        "price_date": d, "n_markets": len(rows), "modal_rs_per_quintal": round(med, 2),
                        "min_rs_per_quintal": min(r["min_price"] or r["modal_price"] for r in rows),
                        "max_rs_per_quintal": max(r["max_price"] or r["modal_price"] for r in rows),
                        "ref_rate_per_uom": round(med / UOM_FROM_QUINTAL[rm["uom"]], 2),
                        "remarks": (f"{mp['match_type']} match. " + variety_note + (mp["note"] or "")
                                    + (f" Price is {age} days old." if age > 0 else "")).strip()})
    cols = ["computed_at", "rm_id", "status", "match_type", "source", "source_commodity", "scope", "price_date", "n_markets",
            "modal_rs_per_quintal", "min_rs_per_quintal", "max_rs_per_quintal", "ref_rate_per_uom", "uom", "remarks"]
    con.executemany(f"INSERT INTO rm_reference_prices ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                    [[r.get(c) for c in cols] for r in results])
    con.commit()
    return results


def latest_rate_for_feed(con, rm_id, as_of=None, max_age_days=7):
    """Used by live_feed.py: (rate, basis_label) or (None, None).
    Actual invoice > market reference, using only prices dated on/before `as_of` and at most max_age_days old."""
    as_of = as_of or date.today()
    try:
        a = con.execute("SELECT rate_per_uom, invoice_date, supplier_invoice_no FROM actual_purchase_rates WHERE rm_id=? "
                        "AND invoice_date <= ? ORDER BY invoice_date DESC, id DESC LIMIT 1", (rm_id, as_of.isoformat())).fetchone()
        if a and (as_of - date.fromisoformat(a[1])).days <= max_age_days * 4:
            return a[0], f"ACTUAL_INVOICE {a[2]} ({a[1]})"
        r = con.execute("SELECT ref_rate_per_uom, price_date, source_commodity, match_type FROM rm_reference_prices "
                        "WHERE rm_id=? AND status='AVAILABLE' AND price_date <= ? ORDER BY price_date DESC, id DESC LIMIT 1",
                        (rm_id, as_of.isoformat())).fetchone()
        if r and (as_of - date.fromisoformat(r[1])).days <= max_age_days:
            return r[0], f"MARKET_REFERENCE Agmarknet {r[2]} {r[3]} ({r[1]})"
    except sqlite3.OperationalError:
        pass  # tables not created yet
    return None, None


# ===========================================================================
# Commands
# ===========================================================================
def cmd_probe(api):
    data = api.get(limit=3)
    recs = data.get("records", [])
    print("Title :", data.get("title"))
    print("Total :", data.get("total"))
    print("Fields:", [f.get("id") for f in data.get("field", [])] or (list(recs[0].keys()) if recs else "none"))
    for r in recs:
        print("  ", r, "->", "OK" if normalise(r) else "NOT PARSEABLE")
    if not recs:
        print("No records returned - check --resource-id.")


def cmd_list_commodities(api, state):
    recs = api.fetch_all({"state": state}, max_records=10000)
    counts = {}
    for r in recs:
        n = normalise(r)
        if n: counts[n["commodity"]] = counts.get(n["commodity"], 0) + 1
    print(f"{len(recs)} records for {state}. Commodities reported:")
    for c, k in sorted(counts.items()):
        print(f"  {c:<45} {k:>5}")


def cmd_fetch(con, api, state, national_fallback):
    mapped = con.execute("SELECT rm_id, source_commodities FROM commodity_mapping WHERE match_type <> 'NONE'").fetchall()
    commodities = sorted({c.strip() for m in mapped for c in (m["source_commodities"] or "").split("|") if c.strip()})
    total_new = 0
    for comm in commodities:
        filters = {"commodity": comm} if national_fallback else {"state": state, "commodity": comm}
        try:
            recs = api.fetch_all(filters)
        except Exception as e:  # keep going; one commodity failing must not stop the run
            print(f"  {comm:<40} ERROR {e}")
            continue
        rows = [n for n in (normalise(r) for r in recs) if n]
        new = store(con, rows, api.resource_id)
        total_new += new
        print(f"  {comm:<40} {len(rows):>4} records, {new:>4} new")
        time.sleep(float(os.environ.get("LIVE_PRICES_PAUSE", "0.5")))
    print(f"Stored {total_new} new market price records.")


def cmd_from_csv(con, path, resource_label):
    with open(path, newline="", encoding="utf-8-sig") as f:
        sample = f.read(4096); f.seek(0)
        dialect = csv.Sniffer().sniff(sample) if sample else csv.excel
        rows = [n for n in (normalise(r) for r in csv.DictReader(f, dialect=dialect)) if n]
    new = store(con, rows, resource_label)
    print(f"Parsed {len(rows)} valid rows from {path}; {new} new records stored.")


def cmd_import_actuals(con, path):
    """CSV columns: rm_id, invoice_date, supplier_name, supplier_invoice_no, qty, uom, rate_per_uom, gst_rate, document_ref"""
    n = 0
    with open(path, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            d = parse_date(r.get("invoice_date", ""))
            rate = parse_price(r.get("rate_per_uom"))
            if not (r.get("rm_id") and d and rate and r.get("supplier_invoice_no")):
                print("  skipped (missing rm_id/date/rate/invoice no):", dict(r)); continue
            cur = con.execute("""INSERT OR IGNORE INTO actual_purchase_rates (rm_id, invoice_date, supplier_name, supplier_invoice_no,
                    qty, uom, rate_per_uom, gst_rate, document_ref, recorded_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                              (r["rm_id"].strip(), d.isoformat(), r.get("supplier_name"), r["supplier_invoice_no"].strip(),
                               parse_price(r.get("qty")), r.get("uom"), rate, parse_price(r.get("gst_rate")),
                               r.get("document_ref"), datetime.now().isoformat(timespec="seconds")))
            n += cur.rowcount
    con.commit()
    print(f"Recorded {n} genuine invoice rates.")


def cmd_status(con):
    print(f"{'RM':<5} {'Raw material':<28} {'Basis':<17} {'Rate':>9} {'UOM':<6} {'Price date':<11} Source / remarks")
    for r in con.execute("SELECT * FROM v_rm_cost_basis ORDER BY rm_id"):
        rate = f"{r['rate_per_uom']:.2f}" if r["rate_per_uom"] is not None else "-"
        info = r["price_source"] or (r["reference_remarks"] or "not computed yet - run --fetch")
        tag = f" [{r['match_type']}]" if r["cost_basis"] != "MISSING" and r["match_type"] == "PROXY" else ""
        print(f"{r['rm_id']:<5} {r['rm_name']:<28} {r['cost_basis']:<17} {rate:>9} {r['uom']:<6} {r['price_date'] or '-':<11} {info[:70]}{tag}")
    print("\nMaterial cost per packet from real-sourced rates (missing ingredients are not priced):")
    for r in con.execute("SELECT * FROM v_product_reference_cost ORDER BY product_id"):
        print(f"  {r['product_name']:<22} Rs {r['real_priced_cost_per_packet'] or 0:>7.2f}  "
              f"coverage {r['coverage_pct_of_material_value'] or 0:>5.1f}% of material value  "
              f"missing: {r['missing_ingredients'] or 'none'}")


def cmd_export(con, outdir):
    os.makedirs(outdir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    sheets = {
        "market_prices": "SELECT * FROM market_prices ORDER BY arrival_date DESC, commodity, market",
        "rm_reference_latest": "SELECT r.* FROM rm_reference_prices r WHERE r.id IN (SELECT MAX(id) FROM rm_reference_prices GROUP BY rm_id) ORDER BY rm_id",
        "rm_reference_history": "SELECT * FROM rm_reference_prices ORDER BY id",
        "rm_cost_basis": "SELECT * FROM v_rm_cost_basis ORDER BY rm_id",
        "product_reference_cost": "SELECT * FROM v_product_reference_cost ORDER BY product_id",
        "commodity_mapping": "SELECT * FROM commodity_mapping ORDER BY rm_id",
        "actual_purchase_rates": "SELECT * FROM actual_purchase_rates ORDER BY invoice_date",
    }
    data = {}
    for name, sql in sheets.items():
        cur = con.execute(sql)
        cols = [c[0] for c in cur.description]
        rows = [list(r) for r in cur.fetchall()]
        data[name] = (cols, rows)
        with open(os.path.join(outdir, f"{name}_{stamp}.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f); w.writerow(cols); w.writerows(rows)
    xlsx = os.path.join(outdir, f"market_prices_{stamp}.xlsx")
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        wb = Workbook(); wb.remove(wb.active)
        about = wb.create_sheet("README")
        for line in [["Order-to-Audit: market reference prices export", ""],
                     ["Exported at", datetime.now().strftime("%d-%b-%Y %H:%M")],
                     ["Source", SOURCE_NAME],
                     ["Meaning", "Wholesale mandi reference prices (Rs/quintal). NOT the price the factory actually paid."],
                     ["Cost basis priority", "ACTUAL_INVOICE > MARKET_REFERENCE > MISSING (never estimated)"],
                     ["PROXY", "Closest traded raw form (e.g. rice for rice flour); processing cost not included"]]:
            about.append(line)
        about.column_dimensions["A"].width = 22; about.column_dimensions["B"].width = 95
        for c in about["A"]: c.font = Font(name="Arial", bold=True)
        for name, (cols, rows) in data.items():
            ws = wb.create_sheet(name[:31]); ws.append(cols)
            for r in rows: ws.append(r)
            for c in ws[1]:
                c.font = Font(name="Arial", bold=True, color="FFFFFF"); c.fill = PatternFill("solid", fgColor="1F4E78")
            for i, col in enumerate(cols, 1):
                ws.column_dimensions[ws.cell(1, i).column_letter].width = min(max(len(col), *(len(str(r[i - 1])) for r in rows[:200])) + 2 if rows else len(col) + 2, 60)
            ws.freeze_panes = "A2"
        wb.save(xlsx)
        print(f"Exported {len(sheets)} CSV files and {xlsx}")
    except ImportError:
        print(f"Exported {len(sheets)} CSV files to {outdir}. (Install openpyxl for the Excel file: pip install openpyxl)")


def main():
    ap = argparse.ArgumentParser(description="Real Agmarknet market reference prices for the Order-to-Audit project")
    ap.add_argument("--db", default="order_to_audit.db")
    ap.add_argument("--resource-id", default=os.environ.get("DATA_GOV_IN_RESOURCE_ID", DEFAULT_RESOURCE_ID))
    ap.add_argument("--state", default="Tamil Nadu")
    ap.add_argument("--national-fallback", action="store_true", help="use all-India markets when the state has no record")
    ap.add_argument("--allow-proxy", action="store_true", help="price PROXY-matched ingredients (always labelled PROXY)")
    ap.add_argument("--probe", action="store_true"); ap.add_argument("--list-commodities", action="store_true")
    ap.add_argument("--fetch", action="store_true"); ap.add_argument("--watch", type=int, default=0, metavar="SECONDS")
    ap.add_argument("--from-csv", metavar="FILE"); ap.add_argument("--import-actuals", metavar="FILE")
    ap.add_argument("--status", action="store_true"); ap.add_argument("--export", action="store_true")
    ap.add_argument("--export-dir", default="exports")
    a = ap.parse_args()
    if not any([a.probe, a.list_commodities, a.fetch, a.from_csv, a.import_actuals, a.status, a.export]):
        ap.print_help(); return

    key = os.environ.get("DATA_GOV_IN_API_KEY", "").strip()
    if a.probe:
        cmd_probe(Api(key, a.resource_id)); return
    if a.list_commodities:
        cmd_list_commodities(Api(key, a.resource_id), a.state); return

    con = connect(a.db)
    if a.import_actuals:
        cmd_import_actuals(con, a.import_actuals)
    if a.from_csv:
        cmd_from_csv(con, a.from_csv, "manual CSV: " + os.path.basename(a.from_csv))
    if a.fetch:
        api = Api(key, a.resource_id)
        while True:
            print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] Fetching {a.state} prices from data.gov.in ...")
            cmd_fetch(con, api, a.state, a.national_fallback)
            compute_reference(con, a.state, a.national_fallback, a.allow_proxy)
            if a.export: cmd_export(con, a.export_dir)
            if not a.watch: break
            print(f"Next fetch in {a.watch} s (Ctrl+C to stop)."); time.sleep(a.watch)
    elif a.from_csv or a.import_actuals:
        compute_reference(con, a.state, a.national_fallback, a.allow_proxy)
    if a.status or a.fetch or a.from_csv or a.import_actuals:
        cmd_status(con)
    if a.export and not a.fetch:
        cmd_export(con, a.export_dir)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
