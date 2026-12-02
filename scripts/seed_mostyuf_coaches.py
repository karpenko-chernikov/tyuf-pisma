#!/usr/bin/env python3
"""Добавить/обновить руководителей команд МосТЮФ (ФИО + телефон + почта) из регистрации."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import db  # noqa: E402

XLSX = Path(__file__).with_name("Registratsia_komand_MosTYuF.xlsx")
FALLBACK = Path("/Users/nikita/Downloads/Registratsia_komand_MosTYuF.xlsx")

STOP = {
    "мбоу",
    "маоу",
    "моу",
    "гбоу",
    "мбоо",
    "аноо",
    "оано",
    "сбп",
    "гбноу",
    "сош",
    "сш",
    "лицей",
    "гимназия",
    "школа",
    "имени",
    "им",
    "г",
    "город",
    "о",
    "область",
    "республика",
    "район",
    "средняя",
    "общеобразовательная",
    "муниципальное",
    "автономное",
    "бюджетное",
    "учреждение",
    "инженерная",
    "бауманская",
}


def _norm(s: str) -> str:
    s = (s or "").casefold().replace("ё", "е")
    s = s.replace("№", " ").replace("#", " ")
    s = re.sub(r"[«»\"'`.,;:()\[\]{}—–-]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _tokens(s: str) -> set[str]:
    return {t for t in _norm(s).split() if t and t not in STOP and (len(t) > 1 or t.isdigit())}


def _team_key(name: str) -> str:
    n = _norm(name)
    n = re.sub(r"\s+", " ", n)
    # частые варианты написания
    aliases = {
        "сунц мгу и все все все": "сунц мгу и все все все",
        "константа нижний новгород кстово": "константа кстово",
        "константа кстово": "константа кстово",
        "константа фрязино": "константа фрязино",
        "130 лицей": "лицей 130",
        "лицей 130": "лицей 130",
        "5 хычинов": "5 хычинов и лимонад с пивзавода",
    }
    if n in aliases:
        return aliases[n]
    if n.startswith("константа") and "кстов" in n:
        return "константа кстово"
    if n.startswith("константа") and "фрязин" in n:
        return "константа фрязино"
    if "сунц мгу" in n and "все" in n:
        return "сунц мгу и все все все"
    if n in {"константа", "константа 33", "константа33"}:
        return n
    return n


def _phone(raw) -> str:
    if raw is None:
        return ""
    s = str(raw).strip()
    if not s or "http" in s.casefold() or "@" in s or ".jpeg" in s.casefold() or ".jpg" in s.casefold():
        return ""
    digits = re.sub(r"\D", "", s)
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    if len(digits) == 10:
        digits = "7" + digits
    if len(digits) != 11 or not digits.startswith("7"):
        return ""
    return "+" + digits


def _name_key(full_name: str) -> str:
    return _norm(full_name)


def _guess_greeting(full_name: str) -> str:
    from app import mailings

    g = mailings._personal_greeting(full_name, "")
    return (g or "").rstrip(",")


def _load_leaders(path: Path) -> list[dict]:
    wb = openpyxl.load_workbook(path, data_only=True)
    # email из «На проход»
    emails: dict[str, str] = {}
    ws2 = wb["На проход"]
    team = None
    for row in list(ws2.iter_rows(values_only=True))[1:]:
        if row[0]:
            team = str(row[0]).strip()
        role = str(row[2] or "").casefold()
        if "руковод" not in role:
            continue
        name = str(row[1] or "").strip()
        email = str(row[7] or "").strip() if row[7] else ""
        if name and email and "@" in email:
            emails[_name_key(name)] = email

    ws = wb["Для оргкомитета"]
    team = school = city = None
    out: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for row in list(ws.iter_rows(values_only=True))[1:]:
        if row[0]:
            team = str(row[0]).strip()
        if row[3]:
            school = str(row[3]).strip()
        if row[7]:
            city = str(row[7]).strip()
        leader = str(row[5] or "").strip()
        if not leader or not team:
            continue
        phone = _phone(row[6])
        job = str(row[10] or "").strip() if row[10] else ""
        email = emails.get(_name_key(leader), "")
        key = (_team_key(team), _name_key(leader), phone)
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "team": team,
                "team_key": _team_key(team),
                "school": school or "",
                "city": city or "",
                "full_name": leader,
                "phone": phone,
                "email": email,
                "job": job,
            }
        )
    return out


def _index_orgs_by_team(conn) -> dict[str, list[dict]]:
    rows = conn.execute(
        """
        SELECT t.id AS team_id, t.name AS team_name, t.participation,
               o.id AS org_id, o.name AS org_name, o.city, o.letter_name
        FROM teams t
        JOIN orgs o ON o.id = t.org_id
        WHERE IFNULL(o.deleted_at, '') = ''
        """
    ).fetchall()
    by: dict[str, list[dict]] = {}
    for r in rows:
        item = dict(r)
        by.setdefault(_team_key(item["team_name"]), []).append(item)
        # также короткий ключ без скобок
        bare = re.sub(r"\([^)]*\)", "", item["team_name"]).strip()
        if bare and _team_key(bare) != _team_key(item["team_name"]):
            by.setdefault(_team_key(bare), []).append(item)
    return by


def _score_school(org: dict, school: str, city: str) -> int:
    if not school:
        return 0
    want = _tokens(school)
    have = _tokens((org.get("org_name") or "") + " " + (org.get("letter_name") or ""))
    score = len(want & have)
    nums_want = set(re.findall(r"\d+", _norm(school)))
    nums_have = set(re.findall(r"\d+", _norm(org.get("org_name") or "")))
    if nums_want and nums_want == nums_have:
        score += 3
    if city and _norm(city).split(",")[0].strip() in _norm(org.get("city") or ""):
        score += 1
    # явные якоря
    blob = _norm((org.get("org_name") or "") + " " + (org.get("letter_name") or ""))
    sch = _norm(school)
    if "летов" in sch and "летов" in blob:
        score += 5
    if "сунц" in sch and "сунц" in blob and "мгу" in blob:
        score += 5
    if "1580" in sch and "1580" in blob:
        score += 5
    if "324" in sch and "324" in blob:
        score += 5
    if "физтех" in sch and "физтех" in blob:
        score += 5
    if "лнмо" in sch.replace(" ", "") or "лно" in sch:
        if "лнмо" in blob or "лно" in blob:
            score += 5
    return score


def _pick_orgs(candidates: list[dict], school: str, city: str) -> list[dict]:
    if not candidates:
        return []
    # уникальные org_id
    uniq = {}
    for c in candidates:
        uniq[c["org_id"]] = c
    items = list(uniq.values())
    if len(items) == 1:
        return items
    scored = sorted(
        (( _score_school(o, school, city), o) for o in items),
        key=lambda x: x[0],
        reverse=True,
    )
    best = scored[0][0]
    if best <= 0:
        # нет уверенного матча по школе — все с этой командой
        return items
    return [o for s, o in scored if s == best or s >= best - 1 and s >= 2]


def _ensure_coach(conn, org_id: int, leader: dict) -> str:
    full_name = leader["full_name"]
    phone = leader["phone"]
    email = leader["email"]
    role = "Руководитель"
    nk = _name_key(full_name)
    people = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM people WHERE org_id = ? ORDER BY id",
            (org_id,),
        )
    ]
    # 1) уже есть этот человек (любая «руководящая» роль)
    for p in people:
        if _name_key(p["full_name"] or "") == nk:
            sets, vals = [], []
            if phone and (p["phone"] or "").strip() != phone:
                sets.append("phone = ?")
                vals.append(phone)
            if email and not (p["email"] or "").strip():
                sets.append("email = ?")
                vals.append(email)
            if not (p["greeting"] or "").strip():
                g = _guess_greeting(full_name)
                if g:
                    sets.append("greeting = ?")
                    vals.append(g)
            role_now = (p["role"] or "").strip()
            if "руковод" not in role_now.casefold() and role_now != "Директор":
                sets.append("role = ?")
                vals.append(role)
            if sets:
                vals.append(p["id"])
                conn.execute(f"UPDATE people SET {', '.join(sets)} WHERE id = ?", vals)
                return "updated"
            return "same"

    # 2) пустая заглушка «Руководитель»
    stub = next(
        (
            p
            for p in people
            if (p["role"] or "") == role
            and not (p["full_name"] or "").strip()
            and not (p["email"] or "").strip()
        ),
        None,
    )
    if stub:
        g = _guess_greeting(full_name)
        conn.execute(
            """
            UPDATE people
            SET full_name = ?, phone = ?, email = ?, greeting = COALESCE(NULLIF(greeting,''), ?)
            WHERE id = ?
            """,
            (full_name, phone, email, g, stub["id"]),
        )
        return "filled-stub"

    g = _guess_greeting(full_name)
    conn.execute(
        """
        INSERT INTO people (org_id, role, full_name, greeting, email, phone)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (org_id, role, full_name, g, email, phone),
    )
    return "inserted"


def main() -> int:
    path = XLSX if XLSX.exists() else FALLBACK
    if not path.exists():
        print(f"no xlsx at {XLSX} or {FALLBACK}", file=sys.stderr)
        return 1
    leaders = _load_leaders(path)
    print(f"leaders in file: {len(leaders)}")
    db.init()
    stats = {"inserted": 0, "updated": 0, "filled-stub": 0, "same": 0, "unmatched": 0}
    unmatched = []
    with db.connect() as conn:
        by_team = _index_orgs_by_team(conn)
        for leader in leaders:
            cands = by_team.get(leader["team_key"]) or []
            # доп. поиск: константа без уточнения города
            if not cands and leader["team_key"].startswith("константа"):
                cands = by_team.get("константа") or []
            orgs = _pick_orgs(cands, leader["school"], leader["city"])
            if not orgs:
                stats["unmatched"] += 1
                unmatched.append(leader)
                print(f"UNMATCHED {leader['team']} / {leader['full_name']} / {leader['school']}")
                continue
            for org in orgs:
                status = _ensure_coach(conn, org["org_id"], leader)
                stats[status] = stats.get(status, 0) + 1
                print(
                    f"{status:12} org#{org['org_id']} {org['org_name'][:40]:40} "
                    f"← {leader['full_name']} {leader['phone'] or '—'} "
                    f"[{leader['team']}]"
                )
    print("stats", stats)
    if unmatched:
        print(f"unmatched {len(unmatched)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
