"""Create the first admin: `uv run python -m app.seed admin admin@example.com --name "Admin"`."""

import argparse
import asyncio
import getpass

from pydantic import TypeAdapter, ValidationError

from app.auth.security import NewPassword, hash_password
from app.db import SessionLocal, engine
from app.models import User


async def create_admin(email: str, password: str, full_name: str) -> None:
    async with SessionLocal() as session:
        session.add(
            User(
                email=email,
                password_hash=hash_password(password),
                full_name=full_name,
                role="admin",
            )
        )
        await session.commit()
    await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.seed")
    sub = parser.add_subparsers(dest="command", required=True)
    admin = sub.add_parser("admin", help="create an admin user")
    admin.add_argument("email")
    admin.add_argument("--name", default="Admin")
    args = parser.parse_args()

    password = getpass.getpass("Password (10+ characters): ")
    try:
        TypeAdapter(NewPassword).validate_python(password)
    except ValidationError as e:
        raise SystemExit(f"Password refused: {e.errors()[0]['msg']}") from None
    asyncio.run(create_admin(args.email, password, args.name))
    print(f"Admin {args.email} created.")


if __name__ == "__main__":
    main()
