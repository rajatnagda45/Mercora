"""Assign variant_group_id to every product in the catalog.

Products that are colour/size variants of the same model (same type, same colour-stripped title)
share one variant_group_id.  Run this after any catalog change.

Usage:
    python scripts/assign_variant_groups.py [--database-url <url>]

The script is idempotent: running it twice gives the same result.
"""

import argparse
import os
import re
import sys

_COLOUR_WORDS = re.compile(
    r"\b(?:black|white|silver|green|blue|red|grey|gray|gold|golden|pink|purple|rose"
    r"|beige|brown|orange|yellow|navy|teal|maroon)\b"
)


def _variant_key(product_type: str, title: str) -> str:
    """The normalised key shared by colour/size variants of the same model."""
    raw = (title or "").lower()
    stripped = _COLOUR_WORDS.sub(" ", raw)
    normalised = re.sub(r"[^a-z0-9]+", " ", stripped).strip()
    return f"{(product_type or 'unknown').lower()}_{normalised}"


def run(database_url: str) -> None:
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(database_url)
    Session = sessionmaker(bind=engine)
    db = Session()

    rows = db.execute(text("SELECT id, type, name, title, variant_group_id FROM products")).fetchall()
    print(f"Loaded {len(rows)} products.")

    updates = []
    for row in rows:
        product_id, ptype, name, title, existing_gid = row
        display_title = title or name or ""
        new_gid = _variant_key(ptype or "", display_title)
        if existing_gid != new_gid:
            updates.append((new_gid, product_id))

    if not updates:
        print("All variant_group_id values are already up to date.")
        db.close()
        return

    print(f"Updating {len(updates)} rows …")
    db.execute(
        text("UPDATE products SET variant_group_id = :gid WHERE id = :pid"),
        [{"gid": gid, "pid": pid} for gid, pid in updates],
    )
    db.commit()
    db.close()

    # Report how many groups were created
    engine2 = create_engine(database_url)
    with engine2.connect() as conn:
        n_groups = conn.execute(
            text("SELECT COUNT(DISTINCT variant_group_id) FROM products WHERE variant_group_id IS NOT NULL")
        ).scalar()
        n_with_variants = conn.execute(
            text(
                "SELECT COUNT(*) FROM products WHERE variant_group_id IN "
                "(SELECT variant_group_id FROM products GROUP BY variant_group_id HAVING COUNT(*) > 1)"
            )
        ).scalar()
    print(f"Done. {n_groups} variant groups; {n_with_variants} products share a group with at least one other.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Assign variant groups to catalog products.")
    parser.add_argument(
        "--database-url",
        default=os.getenv("DATABASE_URL", ""),
        help="SQLAlchemy database URL (defaults to DATABASE_URL env var)",
    )
    args = parser.parse_args()
    if not args.database_url:
        print("Error: provide --database-url or set DATABASE_URL.", file=sys.stderr)
        sys.exit(1)
    run(args.database_url)


if __name__ == "__main__":
    main()
