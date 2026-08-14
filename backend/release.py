"""Railway entry point: prepare the schema, then serve.

Everything the application needs is created on first boot, so a fresh deployment
comes up with an empty database and no seeded records.
"""
from __future__ import annotations

import os

import uvicorn


def main() -> None:
    # Imported here so schema creation happens before the server binds a port.
    from discovery_engine.database import Base, engine, ensure_schema

    ensure_schema()
    Base.metadata.create_all(bind=engine)

    uvicorn.run(
        "gateway:app",
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8000")),
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    main()
