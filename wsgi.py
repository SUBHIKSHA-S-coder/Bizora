"""Production entry point (Docker, Render): `gunicorn wsgi:app`.

Which data the server starts with is chosen by BIZORA_DATASET:

  benchmark      (default) the NIT section 5 master data only - opening stock, the Murukku BOM, Retailer A,
                 Distributor B, Salesman A and B. Reviewers can run the nine steps themselves through the screens.
  benchmark-run  the same master data with the nine steps already done by each role, so every expected
                 result (flour 120 kg, FG 88 packets, invoice 7,875, outstanding 3,875 ...) is visible at once.
  full           the larger invented Order-to-Audit dataset (order_to_audit.db) used in development.

For the two benchmark modes the database is created once at OTA_DATABASE (default /data/bizora_benchmark.db,
falling back to instance/) and reused on later starts. On a host without a persistent disk, such as Render's
free tier, the file is lost on every restart or deploy, so the server starts again from clean section 5 data.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def prepare_database():
    mode = os.environ.get("BIZORA_DATASET", "benchmark").strip().lower()
    if mode == "full":
        return os.environ.get("OTA_DATABASE", os.path.join(HERE, "order_to_audit.db"))
    if mode not in ("benchmark", "benchmark-run"):
        sys.exit(f"BIZORA_DATASET must be benchmark, benchmark-run or full (got {mode!r})")
    default_dir = "/data" if os.path.isdir("/data") and os.access("/data", os.W_OK) else os.path.join(HERE, "instance")
    path = os.environ.get("OTA_DATABASE") or os.path.join(default_dir, "bizora_benchmark.db")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        from seed_benchmark import seed
        seed(path)
        print(f"[bizora] seeded section 5 master data into {path}", flush=True)
        if mode == "benchmark-run":
            from run_benchmark import Runner
            r = Runner(path)
            r.run()
            rows, _ = r.checks()
            print(f"[bizora] benchmark steps run: {sum(1 for x in rows if x[3])}/{len(rows)} checks pass", flush=True)
    os.environ["OTA_DATABASE"] = path            # read by config.Config when it is imported below
    return path


DATABASE = prepare_database()

from app import create_app        # noqa: E402  (config reads OTA_DATABASE at import time)

app = create_app({"DATABASE": DATABASE})


if __name__ == "__main__":
    # Local single command without Docker (works on Windows):  python wsgi.py
    # HOST=0.0.0.0 lets a phone on the same Wi-Fi open http://<this PC's IP>:5000 (for recording the mobile view)
    port, host = int(os.environ.get("PORT", "5000")), os.environ.get("HOST", "127.0.0.1")
    print(f"\n  BIZORA ({os.environ.get('BIZORA_DATASET', 'benchmark')} data: {DATABASE})  ->  http://127.0.0.1:{port}")
    if os.environ.get("BIZORA_DATASET", "benchmark") == "full":
        print("  Logins, password Demo@2026: admin, sm.arun, prod.mgr, stores, accounts, auditor (see README)\n")
    else:
        print("  Logins, password Demo@2026: admin, salesman.a, salesman.b, supervisor, auditor, owner\n")
    app.run(host=host, port=port, debug=False)
