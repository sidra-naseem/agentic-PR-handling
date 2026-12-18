"""Manage users by hand (local, edits cache_data.db):
  python scripts/user.py add <email> <customer_id>   user of that customer
  python scripts/user.py add <email> admin           admin (sees every customer)
  python scripts/user.py password <email>            set a new password
  python scripts/user.py unlock <email>              clear that email's failed-login lock
Password comes from USER_PASSWORD or a hidden prompt. It is never printed or stored in a file."""
import getpass, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import app, auth


def main(argv):
    if len(argv) == 2 and argv[0] == "unlock":
        auth.unlock(app.DB_PATH, argv[1])
        return print("unlocked:", argv[1])
    ok = (len(argv) == 3 and argv[0] == "add" and (argv[2] == "admin" or argv[2].isdigit())) or (
        len(argv) == 2 and argv[0] == "password")
    if not ok:
        return __doc__
    password = os.environ.get("USER_PASSWORD") or getpass.getpass("Password: ")
    try:
        if argv[0] == "password":
            auth.set_password(app.DB_PATH, argv[1], password)
        elif argv[2] == "admin":
            auth.make_admin(app.DB_PATH, argv[1], password)
        else:
            auth.add_user(app.DB_PATH, argv[1], password, int(argv[2]))
    except auth.AuthError as e:
        return f"not done: {e}"
    print("done:", argv[0], argv[1])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
