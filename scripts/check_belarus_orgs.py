#!/usr/bin/env python3
"""Снимок школ региона Беларусь в prod/local DB."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import db  # noqa: E402


def main() -> int:
    db.init()
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT id, region, city, letter_name, name,
                   IFNULL(deleted_at,'') AS deleted_at, phone, address
            FROM orgs
            WHERE kind = 'school'
              AND (
                region = 'Беларусь'
                OR id IN (352, 353, 366, 1017, 1018, 1019, 1020)
                OR letter_name IN (
                  'Лицей БГУ', 'Лицей БНТУ', 'Минская международная гимназия',
                  'Гимназия № 50', 'Гимназия № 61', 'Гимназия № 7', 'Гимназия № 5'
                )
              )
            ORDER BY id
            """
        ).fetchall()
        print(f"rows={len(rows)}")
        for row in rows:
            print(
                f"#{row['id']} region={row['region']!r} city={row['city']!r} "
                f"deleted={row['deleted_at']!r} letter={row['letter_name']!r} "
                f"phone={row['phone']!r}"
            )
            print(f"  name={row['name'][:90]}")
        people = conn.execute(
            """
            SELECT org_id, full_name, email
            FROM people
            WHERE role = 'Директор'
              AND org_id IN (
                SELECT id FROM orgs
                WHERE kind='school' AND region='Беларусь' AND IFNULL(deleted_at,'')=''
              )
            ORDER BY org_id
            """
        ).fetchall()
        print(f"active_belarus_directors={len(people)}")
        for row in people:
            print(f"  org={row['org_id']} {row['full_name']} <{row['email']}>")
        active = conn.execute(
            """
            SELECT COUNT(*) AS n FROM orgs
            WHERE kind='school' AND region='Беларусь' AND IFNULL(deleted_at,'')=''
            """
        ).fetchone()["n"]
        print(f"active_belarus_schools={active}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
