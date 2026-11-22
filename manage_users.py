"""Command-line account tools (for when nobody can sign in as admin).
  python manage_users.py list
  python manage_users.py set-password <username>      (prompts; must change at next sign-in)
  python manage_users.py unlock <username>
Only the user_credentials table is changed."""
import getpass, sys
from config import Config
from services import auth_service
from services.db import open_auth_write


def main(argv):
    con = open_auth_write(Config.DATABASE)
    auth_service.init(con, Config.DEMO_PASSWORD)
    if len(argv) < 2 or argv[1] not in ("list", "set-password", "unlock"):
        print(__doc__); return 1
    if argv[1] == "list":
        for r in con.execute("SELECT u.username, u.role, c.is_enabled, c.locked_until, c.last_login_at FROM users u "
                             "JOIN user_credentials c USING(user_id) ORDER BY u.user_id"):
            print(f"{r[0]:<12} {r[1]:<22} {'enabled' if r[2] else 'DISABLED':<9} locked_until={r[3] or '-':<20} last_login={r[4] or '-'}")
        return 0
    if len(argv) < 3:
        print(__doc__); return 1
    u = con.execute("SELECT user_id FROM users WHERE username=?", (argv[2],)).fetchone()
    if not u:
        print("No such user."); return 1
    cli = {"user_id": "CLI", "username": "command line"}
    if argv[1] == "unlock":
        print(auth_service.admin_unlock(con, cli, u[0], "localhost")[1]); return 0
    p1 = getpass.getpass("New temporary password: "); p2 = getpass.getpass("Repeat: ")
    if p1 != p2:
        print("Passwords do not match."); return 1
    ok, msg = auth_service.admin_reset_password(con, cli, u[0], p1, "localhost")
    print(msg); return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
