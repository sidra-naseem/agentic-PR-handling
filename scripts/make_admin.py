"""Create the admin user in the local database: python scripts/make_admin.py <email>
Password comes from ADMIN_PASSWORD or a hidden prompt. It is never printed or stored in a file."""
import getpass, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import app, auth


def main(argv):
    if len(argv) != 1:
        return __doc__
    password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Admin password: ")
    try:
        auth.make_admin(app.DB_PATH, argv[0], password)
    except auth.AuthError as e:
        return f"not created: {e}"
    print("admin created:", argv[0])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
