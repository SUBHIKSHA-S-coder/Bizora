"""Export every report and the monthly audit pack to Excel and PDF from the command line.

    python export_reports.py                     # latest month with data (October 2026 in the dataset)
    python export_reports.py --month 2026-09
    python export_reports.py --month 2026-10 --out D:\\submission\\reports --csv

Creates  <out>/<month>/audit_pack_<month>.xlsx and .pdf, plus one .xlsx and .pdf per report.
Like starting the app, the first run creates the application's own tables if they are missing
(nothing else). After that the database is opened READ-ONLY: exporting never changes any record.
"""
import argparse, os, sys, time

from config import Config
from services import reports as R, exports as X
from services.db import open_read_only


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--month", help="YYYY-MM (default: latest month with invoices or production)")
    ap.add_argument("--out", default="exports", help="output folder (default: exports)")
    ap.add_argument("--csv", action="store_true", help="also write a CSV for every report")
    ap.add_argument("--db", default=os.environ.get("OTA_DATABASE", Config.DATABASE), help="database file")
    a = ap.parse_args()
    if not os.path.exists(a.db):
        sys.exit(f"Database not found: {a.db}")
    from app import create_app
    create_app({"DATABASE": a.db})                  # make sure the app's tables exist (same as running the app once)
    con = open_read_only(a.db)
    month = a.month or R.latest_month(con)
    start, end = R.month_range(month)
    p = dict(start=start, end=end, month=month, asof=end)
    folder = os.path.join(a.out, month)
    os.makedirs(folder, exist_ok=True)
    company = con.execute("SELECT company_name FROM company").fetchone()[0]
    user = "export_reports.py"
    t0, written = time.time(), []

    def save(name, data):
        path = os.path.join(folder, name)
        with open(path, "wb") as f:
            f.write(data)
        written.append((name, len(data)))

    for fmt in ("xlsx", "pdf"):
        save(f"audit_pack_{month}.{fmt}", X.audit_pack(con, month, user, fmt))
    for key in R.REPORTS:
        res = R.run(con, key, p)
        save(X.filename(key, p, "xlsx"), X.to_xlsx([res], company, user))
        save(X.filename(key, p, "pdf"), X.to_pdf([res], company, user))
        if a.csv:
            save(X.filename(key, p, "csv"), X.to_csv(res))
    con.close()
    s = R.audit_summary(open_read_only(a.db), start, end)
    print(f"{company} - {month} ({start} to {end})")
    print(f"  Output GST Rs {s['output_gst']:,.2f} | Input GST Rs {s['input_gst']:,.2f} | Produced {s['output']:,} pkts | "
          f"Wastage {s['wastage']:,} pkts | Outstanding Rs {s['outstanding']:,.0f} (overdue Rs {s['overdue']:,.0f})")
    print(f"Wrote {len(written)} files to {os.path.abspath(folder)} in {time.time() - t0:.1f} s")
    for name, size in written[:2]:
        print(f"  {name:<55} {size / 1024:>8.1f} KB")
    print(f"  ... and {len(written) - 2} report files")


if __name__ == "__main__":
    main()
