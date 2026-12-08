#!/usr/bin/env python3
"""Слияние дублей orgs: один kind+город+нормализованное имя → одна карточка."""
from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import db  # noqa: E402


def _norm(text: str) -> str:
    text = (text or "").casefold().replace("ё", "е")
    text = text.replace("№", " ").replace("#", " ")
    text = re.sub(r"[«»\"'`.,;:()\[\]{}—–-]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _richness(conn, org_id: int, org: dict) -> tuple:
    people = conn.execute(
        "SELECT COUNT(*) AS n FROM people WHERE org_id = ? AND IFNULL(full_name,'') <> ''",
        (org_id,),
    ).fetchone()["n"]
    mails = conn.execute(
        "SELECT COUNT(*) AS n FROM people WHERE org_id = ? AND IFNULL(email,'') <> ''",
        (org_id,),
    ).fetchone()["n"]
    letters = conn.execute(
        "SELECT COUNT(*) AS n FROM mailing_letters WHERE org_id = ?",
        (org_id,),
    ).fetchone()["n"]
    tags = conn.execute(
        "SELECT COUNT(*) AS n FROM org_tags WHERE org_id = ?",
        (org_id,),
    ).fetchone()["n"]
    filled = sum(
        1
        for key in ("phone", "address", "letter_name", "note")
        if (org.get(key) or "").strip()
    )
    # старше (меньше id) — запасной критерий: стабильнее для старых карточек
    return (people + mails, letters, tags, filled, -org_id)


def _merge_into(conn, keep_id: int, drop_id: int) -> None:
    keep = dict(conn.execute("SELECT * FROM orgs WHERE id = ?", (keep_id,)).fetchone())
    drop = dict(conn.execute("SELECT * FROM orgs WHERE id = ?", (drop_id,)).fetchone())

    fields = {}
    for key in ("region", "city", "letter_name", "phone", "address", "coverage"):
        if not (keep.get(key) or "").strip() and (drop.get(key) or "").strip():
            fields[key] = drop[key]
    keep_note = (keep.get("note") or "").strip()
    drop_note = (drop.get("note") or "").strip()
    if drop_note and drop_note not in keep_note:
        fields["note"] = f"{keep_note}\n\n{drop_note}".strip() if keep_note else drop_note
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE orgs SET {sets} WHERE id = ?", [*fields.values(), keep_id])

    # tags
    for row in conn.execute("SELECT tag FROM org_tags WHERE org_id = ?", (drop_id,)):
        try:
            conn.execute(
                "INSERT OR IGNORE INTO org_tags (org_id, tag) VALUES (?, ?)",
                (keep_id, row["tag"]),
            )
        except Exception:
            pass

    # people: fill empty director/coach fields; add missing roles
    keep_people = {
        (row["role"] or ""): dict(row)
        for row in conn.execute("SELECT * FROM people WHERE org_id = ?", (keep_id,))
    }
    for row in conn.execute("SELECT * FROM people WHERE org_id = ?", (drop_id,)):
        role = row["role"] or "Контакт"
        cur = keep_people.get(role)
        if cur is None:
            conn.execute(
                """
                INSERT INTO people (org_id, role, full_name, greeting, email, phone)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    keep_id,
                    role,
                    row["full_name"] or "",
                    row["greeting"] or "",
                    row["email"] or "",
                    row["phone"] or "",
                ),
            )
            continue
        updates = {}
        for key in ("full_name", "greeting", "email", "phone"):
            if not (cur.get(key) or "").strip() and (row[key] or "").strip():
                updates[key] = row[key]
        if updates:
            sets = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(
                f"UPDATE people SET {sets} WHERE id = ?",
                [*updates.values(), cur["id"]],
            )

    # teams
    keep_teams = {
        (row["name"] or "").casefold()
        for row in conn.execute("SELECT name FROM teams WHERE org_id = ?", (keep_id,))
    }
    for row in conn.execute("SELECT name, participation FROM teams WHERE org_id = ?", (drop_id,)):
        name = row["name"] or ""
        if name.casefold() in keep_teams:
            continue
        conn.execute(
            "INSERT INTO teams (org_id, name, participation) VALUES (?, ?, ?)",
            (keep_id, name, row["participation"] or ""),
        )

    # mailing_letters: UNIQUE(mailing_id, org_id)
    for row in conn.execute("SELECT * FROM mailing_letters WHERE org_id = ?", (drop_id,)):
        exists = conn.execute(
            "SELECT id FROM mailing_letters WHERE mailing_id = ? AND org_id = ?",
            (row["mailing_id"], keep_id),
        ).fetchone()
        if exists:
            # перенести события на письмо keep, удалить дубль
            conn.execute(
                "UPDATE mailing_events SET letter_id = ? WHERE letter_id = ?",
                (exists["id"], row["id"]),
            )
            conn.execute("DELETE FROM mailing_letters WHERE id = ?", (row["id"],))
        else:
            conn.execute(
                "UPDATE mailing_letters SET org_id = ? WHERE id = ?",
                (keep_id, row["id"]),
            )

    conn.execute(
        "INSERT INTO org_edits (org_id, at, by_user, detail) VALUES (?, datetime('now'), ?, ?)",
        (keep_id, "dedupe", f"Слит дубль #{drop_id}"),
    )
    # soft-delete loser
    conn.execute(
        "UPDATE orgs SET deleted_at = COALESCE(NULLIF(deleted_at,''), datetime('now')) WHERE id = ?",
        (drop_id,),
    )
    conn.execute(
        "INSERT INTO org_edits (org_id, at, by_user, detail) VALUES (?, datetime('now'), ?, ?)",
        (drop_id, "dedupe", f"Дубль → #{keep_id}"),
    )


def main() -> int:
    db.init()
    dry = "--dry" in sys.argv
    with db.connect() as conn:
        orgs = [
            dict(row)
            for row in conn.execute(
                """
                SELECT id, kind, region, city, name, phone, address, letter_name, note, coverage
                FROM orgs
                WHERE IFNULL(deleted_at, '') = ''
                """
            )
        ]
        groups: dict[tuple, list[dict]] = defaultdict(list)
        for org in orgs:
            key = (org["kind"], _norm(org.get("city") or ""), _norm(org.get("name") or ""))
            if not key[1] and not key[2]:
                continue
            groups[key].append(org)

        merged = 0
        for key, items in sorted(groups.items(), key=lambda x: -len(x[1])):
            if len(items) < 2:
                continue
            ranked = sorted(items, key=lambda o: _richness(conn, o["id"], o), reverse=True)
            keep = ranked[0]
            print(
                f"dup×{len(items)} {key[0]} {key[1] or '—'} | {key[2][:60]} "
                f"→ keep #{keep['id']} drop {[o['id'] for o in ranked[1:]]}"
            )
            if dry:
                continue
            for drop in ranked[1:]:
                _merge_into(conn, keep["id"], drop["id"])
                merged += 1

    print(f"{'dry-run, ' if dry else ''}слито дублей: {merged}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
