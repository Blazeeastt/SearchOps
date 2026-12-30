"""Creates or updates the tables and sets the passwords of the two limited roles.

    python -m searchops.migrate

Docker Compose applies the schema by itself. Elsewhere, run this once with the admin credentials.
"""

from __future__ import annotations

import os

import psycopg
from psycopg import sql

from searchops.settings import REPO, settings

ROLES = {"searchops_reader": "READER_PASSWORD", "searchops_proposer": "PROPOSER_PASSWORD"}


def main() -> None:
    with psycopg.connect(settings().database_url, autocommit=True) as db:
        db.execute((REPO / "db/schema.sql").read_text())
        for role, variable in ROLES.items():
            if password := os.environ.get(variable):
                db.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(password)))
    print("the schema is up to date")


if __name__ == "__main__":
    main()
