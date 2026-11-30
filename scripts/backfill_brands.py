"""Backfill brand_id for products where it is NULL but p.brand can be resolved against the brands table.

For products whose raw brand still doesn't match any brand after resolution, clear the raw brand
string if it looks like it was parsed from the product title (single word, matches the first word
of the title) — these are ingestion artefacts, not real brand names.

Idempotent: running it multiple times is safe.

Usage:
    python scripts/backfill_brands.py [--database-url postgresql://...]
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


def _first_word(text: str) -> str:
    return text.strip().split()[0].lower() if text and text.strip() else ""


def run(database_url: str) -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.catalog.runtime import fold_brand
    from app.db.database import Base
    from app.models.product import Brand, Product

    engine = create_engine(database_url)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    db = Session()

    try:
        brands = {fold_brand(b.name): b.id for b in db.query(Brand)}
        for b in db.query(Brand):
            for alias in b.aliases or []:
                brands.setdefault(fold_brand(alias), b.id)

        products = db.query(Product).filter(Product.brand_id.is_(None)).all()
        resolved = cleared = 0
        for p in products:
            raw = (p.brand or "").strip()
            if not raw:
                continue
            bid = brands.get(fold_brand(raw))
            if bid is not None:
                p.brand_id = bid
                resolved += 1
            elif len(raw.split()) == 1 and _first_word(p.title or p.name) == raw.lower():
                p.brand = None
                cleared += 1

        db.commit()
        print(f"backfill_brands: resolved={resolved} brand_ids, cleared={cleared} bad raw brands")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""))
    args = parser.parse_args()
    if not args.database_url:
        sys.exit("Pass --database-url or set DATABASE_URL")
    run(args.database_url)
