"""Let a customer's person sign up: python scripts/invite.py <email> <customer_id>
The invite is used up by their signup. Run locally; it edits cache_data.db."""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import app, auth


def main(argv):
    if len(argv) != 2 or not argv[1].isdigit():
        return __doc__
    try:
        auth.add_invite(app.DB_PATH, argv[0], int(argv[1]))
    except auth.AuthError as e:
        return f"not invited: {e}"
    print("invited:", argv[0], "for customer", argv[1])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
