"""Give (or take away) Kraftly platform-admin rights: see every shop, suspend shops, approve payments (M4).

    .venv\\Scripts\\python.exe scripts\\make_platform_admin.py you@example.com
    .venv\\Scripts\\python.exe scripts\\make_platform_admin.py you@example.com --revoke

The user must already exist (sign up first, or use a username such as `owner`). They sign in again to see the
Platform page.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import or_  # noqa: E402

from app.core.database import migrate, system_session  # noqa: E402
from app.models import User  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("who", help="email address or username")
    ap.add_argument("--revoke", action="store_true", help="remove platform-admin rights")
    args = ap.parse_args()
    migrate()
    who = args.who.strip().lower()
    with system_session() as db:
        user = db.query(User).filter(or_(User.email == who, User.username == who)).first()
        if not user:
            sys.exit(f"No user with email or username {who!r}.")
        user.is_platform_admin = not args.revoke
        user.token_version += 1          # current sessions end; the next login carries the new rights
        db.commit()
        print(f"{user.username}: platform admin = {user.is_platform_admin}")


if __name__ == "__main__":
    main()
