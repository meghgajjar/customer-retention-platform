"""Create a local application account using a hidden password prompt."""

import argparse
import re
import warnings
from getpass import GetPassWarning, getpass
from uuid import uuid4

from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from backend.database import SessionLocal
from backend.models import UserRecord


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username")
    parser.add_argument(
        "--role",
        choices=("analyst", "viewer"),
        default="viewer",
    )
    args = parser.parse_args()

    username = args.username.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{2,49}", username):
        parser.error(
            "Username must contain 3–50 lowercase letters, digits, "
            "underscores, or hyphens, starting with a letter or digit."
        )

    try:
        with SessionLocal() as db:
            existing = db.scalar(
                select(UserRecord.user_id)
                .where(UserRecord.username == username)
            )
            if existing is not None:
                raise SystemExit("That username already exists. No changes made.")

        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            password = getpass("New application password: ")
            confirmation = getpass("Confirm password: ")

        if password != confirmation:
            raise SystemExit("Passwords did not match. No account created.")
        if not 15 <= len(password) <= 128:
            raise SystemExit(
                "Use a password between 15 and 128 characters."
            )
        if not password.strip():
            raise SystemExit("Password cannot contain only whitespace.")

        password_hash = PasswordHash.recommended().hash(password)

        with SessionLocal.begin() as db:
            db.add(
                UserRecord(
                    user_id=uuid4(),
                    username=username,
                    password_hash=password_hash,
                    role=args.role,
                    is_active=True,
                )
            )

    except GetPassWarning:
        raise SystemExit(
            "A hidden password prompt is unavailable. "
            "Run this command directly in Terminal."
        ) from None
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("\nCancelled. No account created.") from None
    except IntegrityError:
        raise SystemExit(
            "Account could not be created; the username may already exist."
        ) from None
    except SQLAlchemyError:
        raise SystemExit(
            "Database operation failed. Check that PostgreSQL is running."
        ) from None

    print(f"Created {args.role} account: {username}")


if __name__ == "__main__":
    main()
