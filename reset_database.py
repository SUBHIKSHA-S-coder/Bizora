"""Restore order_to_audit.db to the original dataset (from backups/order_to_audit_original.db).
The current working database is copied to backups/ first, so nothing is lost.
Demo accounts are re-created with the demo password the next time the app starts.
    python reset_database.py"""
import os, shutil, sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "order_to_audit.db")
ORIGINAL = os.path.join(HERE, "backups", "order_to_audit_original.db")

if __name__ == "__main__":
    if not os.path.exists(ORIGINAL):
        sys.exit("backups/order_to_audit_original.db is missing - cannot reset.")
    if input("Replace order_to_audit.db with the original dataset? A copy of the current file is kept. (y/n) ").strip().lower() != "y":
        sys.exit("Cancelled.")
    if os.path.exists(WORK):
        keep = os.path.join(HERE, "backups", f"order_to_audit_before_reset_{datetime.now():%Y%m%d_%H%M%S}.db")
        shutil.copy2(WORK, keep)
        print("Current database saved as", keep)
    for ext in ("-wal", "-shm", "-journal"):
        if os.path.exists(WORK + ext):
            os.remove(WORK + ext)
    shutil.copy2(ORIGINAL, WORK)
    print("Reset done. Start the app with: python app.py")
