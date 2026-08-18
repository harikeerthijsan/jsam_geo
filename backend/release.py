"""Railway entry point: prepare the schema, then serve.

Everything the application needs is created on first boot, so a fresh deployment
comes up with an empty database: no projects, no candidates, no findings. The one
row that must exist is the administrator account, because the API is entirely
behind a login and nothing else can create the first user.
"""
from __future__ import annotations

import os

import uvicorn


def ensure_admin_user() -> None:
    """Create or refresh the administrator sign-in from the environment.

    Safe to repeat: an existing account has its password and role reapplied, so
    rotating DEMO_ADMIN_PASSWORD and redeploying changes the password rather
    than failing on the unique email.
    """
    from sqlalchemy import select

    from discovery_engine.auth import hash_password
    from discovery_engine.config import get_settings
    from discovery_engine.database import SessionLocal
    from discovery_engine.models import User, UserRole

    settings = get_settings()
    email = settings.demo_admin_email.strip().lower()

    db = SessionLocal()
    try:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            db.add(
                User(
                    email=email,
                    full_name="JSAN Administrator",
                    password_hash=hash_password(settings.demo_admin_password),
                    role=UserRole.SUPER_ADMIN,
                    is_active=True,
                )
            )
            print(f"Created administrator account {email}.")
        else:
            user.password_hash = hash_password(settings.demo_admin_password)
            user.role = UserRole.SUPER_ADMIN
            user.is_active = True
            print(f"Refreshed administrator account {email}.")
        db.commit()
    finally:
        db.close()


def main() -> None:
    # Imported here so schema creation happens before the server binds a port.
    from discovery_engine.database import Base, engine, ensure_schema

    # Importing the models registers every table on Base.metadata. Without it
    # create_all() has nothing to create and the seeding below fails on a fresh
    # database with "no such table: users".
    from discovery_engine import models  # noqa: F401

    ensure_schema()
    Base.metadata.create_all(bind=engine)
    ensure_admin_user()

    uvicorn.run(
        "gateway:app",
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8000")),
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    main()
