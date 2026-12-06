"""Синхронизация ФИО/тел/адресов регцентров из scripts/centers_leaders_sync.json.

Заполняет только пустые поля. Запуск при деплое (docker-entrypoint).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import db  # noqa: E402

DATA = Path(__file__).resolve().parent / "centers_leaders_sync.json"

_FIO_RE = re.compile(
    r"^[А-ЯЁ][а-яё\-]+(?:\s+[А-ЯЁ][а-яё\-]+){1,3}$"
)


def _greeting(fio: str) -> str:
    parts = [p for p in fio.split() if p]
    if len(parts) >= 3:
        name = f"{parts[1]} {parts[2]}"
    elif len(parts) == 2:
        name = parts[1]
    else:
        name = fio
    female = name.endswith(("а", "я", "на", "ва", "ая"))
    word = "Уважаемая" if female else "Уважаемый"
    return f"{word} {name}"


def _apply_leader(conn, org_id: int, role: str, fio: str) -> bool:
    fio = re.sub(r"\s+", " ", (fio or "").strip())
    if not fio or not _FIO_RE.match(fio):
        return False
    greet = _greeting(fio)
    named = conn.execute(
        "SELECT 1 FROM people WHERE org_id = ? AND COALESCE(full_name, '') <> ''",
        (org_id,),
    ).fetchone()
    if named:
        return False
    # обновить пустую карточку Директор/Руководитель/Контакт
    for prefer in (role, "Директор", "Руководитель", "Контакт"):
        row = conn.execute(
            "SELECT id FROM people WHERE org_id = ? AND role = ? AND COALESCE(full_name, '') = '' LIMIT 1",
            (org_id, prefer),
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE people SET role = ?, full_name = ?, greeting = ? WHERE id = ?",
                (role, fio, greet, row["id"]),
            )
            return True
    conn.execute(
        "INSERT INTO people (org_id, role, full_name, greeting, email, phone) VALUES (?, ?, ?, ?, '', '')",
        (org_id, role, fio, greet),
    )
    return True


def main() -> int:
    if not DATA.exists():
        print(f"skip: no {DATA.name}")
        return 0
    rows = json.loads(DATA.read_text(encoding="utf-8"))
    applied = {"leader": 0, "phone": 0, "address": 0}
    with db.connect() as conn:
        for row in rows:
            oid = row.get("id")
            if not oid:
                continue
            org = conn.execute(
                "SELECT id, phone, address FROM orgs WHERE id = ? AND kind = 'center'",
                (oid,),
            ).fetchone()
            if not org:
                continue
            leader = row.get("leader") or {}
            fio = (leader.get("full_name") or "").strip()
            role = (leader.get("role") or "Руководитель").strip() or "Руководитель"
            if fio and _apply_leader(conn, oid, role, fio):
                applied["leader"] += 1
            phone = (row.get("phone") or "").strip()
            if phone and not (org["phone"] or "").strip():
                conn.execute("UPDATE orgs SET phone = ? WHERE id = ?", (phone, oid))
                applied["phone"] += 1
            address = (row.get("address") or "").strip()
            if address and not (org["address"] or "").strip():
                conn.execute("UPDATE orgs SET address = ? WHERE id = ?", (address, oid))
                applied["address"] += 1
    print(
        "sync_center_leaders:",
        f"leader+{applied['leader']}",
        f"phone+{applied['phone']}",
        f"address+{applied['address']}",
        f"rows={len(rows)}",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
