"""Print the SQL that adds a user to the Cloudflare D1 (the Worker uses its own PBKDF2 hash):
  python scripts/worker_user.py <email> <customer_id>   user of that customer
  python scripts/worker_user.py <email> admin           admin
Password from USER_PASSWORD or a hidden prompt. Only a hash is printed. Save the output under .agent/
(git-ignored) and run it with: wrangler d1 execute cache-mgmt --remote --file .agent/user.sql"""
import getpass, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import auth


def main(argv):
    if len(argv) != 2 or not (argv[1] == "admin" or argv[1].isdigit()):
        return __doc__
    password = os.environ.get("USER_PASSWORD") or getpass.getpass("Password: ")
    try:
        print(auth.worker_user_sql(argv[0], password, None if argv[1] == "admin" else int(argv[1])), end="")
    except auth.AuthError as e:
        return f"not done: {e}"


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
