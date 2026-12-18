"""Forgotten password: python scripts/reset_password.py <email>
Prints a one-time token (valid 1 hour). Give it to the user privately; they send it with a new
password to POST /api/reset. Run locally, as the admin; the admin's own account works the same way."""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import app, auth


def main(argv):
    if len(argv) != 1:
        return __doc__
    try:
        token = auth.issue_reset(app.DB_PATH, argv[0])
    except auth.AuthError as e:
        return f"no reset issued: {e}"
    print(f"reset token for {argv[0]} (valid {auth.RESET_HOURS} hour, single use):")
    print(token)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
