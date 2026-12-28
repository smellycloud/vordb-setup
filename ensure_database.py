#!/usr/bin/env python3
"""Ensure the configured ArcadeDB database exists; used by start.sh."""

from __future__ import annotations

import sys
import time

from create_user import ServiceError, ensure_database, load_env, load_settings


def main() -> int:
    """Create the configured database when missing and return an exit status."""
    settings = load_settings()
    env = load_env()
    database = settings["database"]
    last: Exception | None = None
    for _ in range(30):
        try:
            result = ensure_database(
                settings["url"].rstrip("/"),
                env.get("ARCADEDB_ROOT_PASSWORD", ""),
                database,
            )
        except ServiceError as exc:
            last = exc
            time.sleep(1)
            continue
        print(f"ArcadeDB database: {result}")
        return 0
    print(f"ArcadeDB database: failed - {last}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
