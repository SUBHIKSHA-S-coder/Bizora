"""Phase 5 - real market reference prices (AGMARKNET via data.gov.in) and the live-feed status.

Writes go through live_prices.py's own functions on a separate connection (they only touch the
market tables: market_prices, rm_reference_prices, actual_purchase_rates, commodity_mapping) and are
recorded in app_audit_trail. Price rules, unchanged from live_prices.py:
    ACTUAL_INVOICE (genuine supplier invoice)  >  MARKET_REFERENCE (Agmarknet)  >  MISSING (never estimated)
"""
import contextlib
import csv
import io
import os
import tempfile
from datetime import date, datetime

import live_prices as LP
from . import transactions as T
from .db import table_exists

STATE = "Tamil Nadu"
FRESH_DAYS = 7
FEED_RUNNING_SECONDS = 120


def init(path):
    """Create the market tables and views (new objects only) and seed the default ingredient mapping."""
    LP.connect(path).close()


def _con(path):
    return LP.connect(path)       # executescript(SCHEMA) is idempotent; row_factory = Row


# ------------------------------------------------------------------ reads (use the read-only connection)
def cost_basis(con):
    rows = [dict(r) for r in con.execute("SELECT * FROM v_rm_cost_basis ORDER BY rm_id")]
    for r in rows:
        r["age_days"] = (date.today() - date.fromisoformat(r["price_date"])).days if r["price_date"] else None
        r["stale"] = r["age_days"] is not None and r["cost_basis"] == "MARKET_REFERENCE" and r["age_days"] > FRESH_DAYS
    return rows


def product_reference_cost(con):
    return [dict(r) for r in con.execute("SELECT * FROM v_product_reference_cost ORDER BY product_id")]


def summary(con):
    n = con.execute("SELECT COUNT(*), MIN(arrival_date), MAX(arrival_date), MAX(fetched_at), COUNT(DISTINCT commodity), "
                    "COUNT(DISTINCT market) FROM market_prices").fetchone()
    basis = cost_basis(con)
    return dict(records=n[0], first_date=n[1], last_date=n[2], last_fetch=n[3], commodities=n[4], markets=n[5],
                actual=sum(1 for b in basis if b["cost_basis"] == "ACTUAL_INVOICE"),
                market=sum(1 for b in basis if b["cost_basis"] == "MARKET_REFERENCE"),
                missing=sum(1 for b in basis if b["cost_basis"] == "MISSING"), total=len(basis),
                api_key_set=bool(os.environ.get("DATA_GOV_IN_API_KEY", "").strip()))


def history(con, rm_id, limit_days=120):
    """Daily median-of-markets reference rate history for one raw material (from rm_reference_prices)."""
    return [dict(r) for r in con.execute(
        "SELECT price_date, ref_rate_per_uom, n_markets, source_commodity, scope FROM rm_reference_prices r "
        "WHERE rm_id=? AND status='AVAILABLE' AND id = (SELECT MAX(id) FROM rm_reference_prices r2 WHERE r2.rm_id=r.rm_id AND r2.price_date=r.price_date) "
        "ORDER BY price_date DESC LIMIT ?", (rm_id, limit_days))][::-1]


def recent_records(con, commodity="", limit=150):
    return con.execute("SELECT * FROM market_prices WHERE (?='' OR commodity=?) ORDER BY arrival_date DESC, commodity, market LIMIT ?",
                       (commodity, commodity, limit)).fetchall()


def ledger_vs_market(con):
    """Weighted-average ledger rate (includes the simulated dataset) next to the real reference, where one exists."""
    rates = T.rm_avg_rates(con)
    out = []
    for b in cost_basis(con):
        led = rates.get(b["rm_id"])
        ref = b["rate_per_uom"] if b["cost_basis"] != "MISSING" else None
        out.append(dict(b, ledger_rate=round(led, 2) if led is not None else None,
                        diff_pct=round((led - ref) * 100 / ref, 1) if (ref and led is not None) else None))
    return out


# ------------------------------------------------------------------ writes
def _audit(con, user, action, ref, detail, before=None, after=None):
    T.audit(con, user, action, "Market", ref, None, detail, before, after)
    con.commit()


class FetchError(Exception):
    pass


def fetch(path, user, national=False, allow_proxy=False, api=None):
    """Fetch today's Agmarknet prices for every mapped ingredient. `api` can be injected (tests)."""
    if api is None:
        key = os.environ.get("DATA_GOV_IN_API_KEY", "").strip()
        if not key:
            raise FetchError("DATA_GOV_IN_API_KEY is not set on this computer. Set it in the terminal and restart the app "
                             "(see README), or upload an Agmarknet CSV instead.")
        api = LP.Api(key, os.environ.get("DATA_GOV_IN_RESOURCE_ID", LP.DEFAULT_RESOURCE_ID))
    con, out = _con(path), io.StringIO()
    try:
        before = con.execute("SELECT COUNT(*) FROM market_prices").fetchone()[0]
        with contextlib.redirect_stdout(out):
            LP.cmd_fetch(con, api, STATE, national)
            LP.compute_reference(con, STATE, national, allow_proxy)
        added = con.execute("SELECT COUNT(*) FROM market_prices").fetchone()[0] - before
        _audit(con, user, "MARKET_PRICES_FETCHED", "AGMARKNET", f"{added} new records; national fallback={national}, proxy={allow_proxy}")
        return added, out.getvalue()
    except SystemExit as e:                     # live_prices exits on a rejected key
        raise FetchError(str(e))
    except Exception as e:                      # network / API problems are reported, never hidden
        raise FetchError(f"Fetch failed: {e}. Try 'python live_prices.py --probe' in a terminal.")
    finally:
        con.close()


def upload_csv(path, user, file_storage, national=False, allow_proxy=False):
    """Import an Agmarknet CSV downloaded from agmarknet.gov.in / data.gov.in."""
    name = os.path.basename(file_storage.filename or "upload.csv")
    if not name.lower().endswith(".csv"):
        raise FetchError("Upload a .csv file downloaded from Agmarknet / data.gov.in.")
    fd, tmp = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    try:
        file_storage.save(tmp)
        con, out = _con(path), io.StringIO()
        try:
            before = con.execute("SELECT COUNT(*) FROM market_prices").fetchone()[0]
            with contextlib.redirect_stdout(out):
                try:
                    LP.cmd_from_csv(con, tmp, "manual CSV: " + name)
                except (csv.Error, UnicodeDecodeError) as e:
                    raise FetchError(f"Could not read the CSV: {e}")
                LP.compute_reference(con, STATE, national, allow_proxy)
            added = con.execute("SELECT COUNT(*) FROM market_prices").fetchone()[0] - before
            parsed = out.getvalue().split("Parsed ")[1].split(" ")[0] if "Parsed " in out.getvalue() else "0"
            if parsed == "0":
                raise FetchError("No valid price rows found. The file needs commodity, date and modal price columns.")
            _audit(con, user, "MARKET_CSV_IMPORTED", name[:60], f"{parsed} valid rows, {added} new records")
            return int(parsed), added
        finally:
            con.close()
    finally:
        os.remove(tmp)


def recompute(path, user, national=False, allow_proxy=False):
    con = _con(path)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            res = LP.compute_reference(con, STATE, national, allow_proxy)
        _audit(con, user, "REFERENCE_RECOMPUTED", "AGMARKNET", f"{sum(1 for r in res if r['status'] == 'AVAILABLE')} of {len(res)} materials priced")
        return res
    finally:
        con.close()


def add_invoice_rate(path, user, form):
    """Record a GENUINE supplier invoice rate. Invoice number and a document reference are required."""
    rm = (form.get("rm_id") or "").strip()
    inv = (form.get("supplier_invoice_no") or "").strip()
    doc = (form.get("document_ref") or "").strip()
    supplier = (form.get("supplier_name") or "").strip()
    con = _con(path)
    try:
        m = con.execute("SELECT * FROM raw_materials WHERE rm_id=?", (rm,)).fetchone()
        if not m:
            raise T.BusinessError("Choose a raw material.")
        try:
            d = date.fromisoformat(form.get("invoice_date") or "")
        except ValueError:
            raise T.BusinessError("Enter the invoice date.")
        if d > date.today():
            raise T.BusinessError("Invoice date cannot be in the future.")
        if not supplier or not inv:
            raise T.BusinessError("Supplier name and supplier invoice number are required.")
        if len(doc) < 3:
            raise T.BusinessError("Give the document reference (scan file name or file number) - only genuine invoices may be recorded.")
        rate = T._num(form.get("rate_per_uom"), "Rate")
        qty = T._num(form.get("qty"), "Quantity") if (form.get("qty") or "").strip() else None
        gst = T._num(form.get("gst_rate"), "GST rate", allow_zero=True) if (form.get("gst_rate") or "").strip() else None
        if con.execute("SELECT 1 FROM actual_purchase_rates WHERE rm_id=? AND supplier_invoice_no=?", (rm, inv)).fetchone():
            raise T.BusinessError("This invoice is already recorded for this material.")
        con.execute("INSERT INTO actual_purchase_rates (rm_id, invoice_date, supplier_name, supplier_invoice_no, qty, uom, rate_per_uom, gst_rate, "
                    "document_ref, recorded_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (rm, d.isoformat(), supplier[:80], inv[:40], qty, m["uom"], rate, gst, doc[:120], T.now_str()))
        _audit(con, user, "INVOICE_RATE_RECORDED", rm, f"{m['rm_name']} ₹ {rate:g}/{m['uom']} - {supplier} invoice {inv} ({d.isoformat()})",
               None, dict(rate_per_uom=rate, invoice=inv, document_ref=doc))
    finally:
        con.close()


def update_mapping(path, user, rm_id, form):
    match = form.get("match_type")
    if match not in ("EXACT", "PROXY", "NONE"):
        raise T.BusinessError("Choose EXACT, PROXY or NONE.")
    cands = "|".join(c.strip() for c in (form.get("source_commodities") or "").split("|") if c.strip())
    if match != "NONE" and not cands:
        raise T.BusinessError("Enter at least one Agmarknet commodity name, or choose NONE.")
    con = _con(path)
    try:
        before = con.execute("SELECT * FROM commodity_mapping WHERE rm_id=?", (rm_id,)).fetchone()
        if not before:
            raise T.BusinessError("Material not found in the mapping.")
        new = dict(source_commodities=cands if match != "NONE" else "", variety_contains=(form.get("variety_contains") or "").strip()[:40],
                   match_type=match, note=(form.get("note") or "").strip()[:200])
        con.execute("UPDATE commodity_mapping SET source_commodities=?, variety_contains=?, match_type=?, note=? WHERE rm_id=?",
                    (new["source_commodities"], new["variety_contains"], match, new["note"], rm_id))
        _audit(con, user, "MAPPING_UPDATED", rm_id, f"{rm_id} → {match} {cands}", {k: before[k] for k in new}, new)
    finally:
        con.close()
    recompute(path, user)


# ------------------------------------------------------------------ live feed (simulated) status
def feed_status(con):
    if not table_exists(con, "event_log"):
        return dict(started=False, running=False, last_event=None, seconds_ago=None, last_hour=0, today=0, by_type=[])
    last = con.execute("SELECT MAX(event_time) FROM event_log").fetchone()[0]
    if not last:
        return dict(started=False, running=False, last_event=None, seconds_ago=None, last_hour=0, today=0, by_type=[])
    secs = int((datetime.now() - datetime.fromisoformat(last)).total_seconds())
    hour_ago = datetime.fromtimestamp(datetime.now().timestamp() - 3600).strftime("%Y-%m-%d %H:%M:%S")
    today = date.today().isoformat()
    return dict(started=True, running=0 <= secs <= FEED_RUNNING_SECONDS, last_event=last, seconds_ago=secs,
                last_hour=con.execute("SELECT COUNT(*) FROM event_log WHERE event_time >= ?", (hour_ago,)).fetchone()[0],
                today=con.execute("SELECT COUNT(*) FROM event_log WHERE event_time >= ?", (today,)).fetchone()[0],
                by_type=[dict(type=r[0], n=r[1]) for r in con.execute(
                    "SELECT event_type, COUNT(*) FROM event_log WHERE event_time >= ? GROUP BY event_type ORDER BY 2 DESC", (today,))])
