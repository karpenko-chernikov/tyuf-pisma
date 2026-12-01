#!/usr/bin/env python3
"""Импорт школ из «школы-рядом-директора.xlsx» с меткой «Для карандаша»."""
from __future__ import annotations

import re
import sys
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import db  # noqa: E402
from app.mailings import _personal_greeting  # noqa: E402

SOURCE_CANDIDATES = [
    ROOT / "scripts" / "fixtures" / "школы-рядом-директора.xlsx",
    ROOT / "data" / "школы-рядом-директора.xlsx",
    Path("/Users/nikita/Projects/vip-school/meetings/школы-рядом-директора.xlsx"),
]

STOP = {
    "гбоу",
    "мбоу",
    "маоу",
    "сош",
    "лицей",
    "гимназия",
    "школа",
    "школы",
    "имени",
    "им",
    "г",
    "город",
    "москва",
    "московская",
    "область",
    "муниципальное",
    "бюджетное",
    "общеобразовательное",
    "учреждение",
    "средняя",
    "специальная",
    "коррекционная",
    "инженерная",
    "бауманская",
    "академическая",
    "дважды",
    "героя",
    "герой",
    "советского",
    "союза",
    "российской",
    "федерации",
}

# имена без «№» → номер для сопоставления с уже существующими карточками
ALIAS_NUMBER = {
    "пятьдесят седьмая школа": "57",
    "лицей вторая школа имени в ф овчинникова": "2",
    "лицей вторая школа": "2",
}


def _clean(value) -> str:
    if value is None:
        return ""
    return str(value).replace("\xa0", " ").strip()


def _norm(text: str) -> str:
    text = (text or "").casefold().replace("ё", "е")
    text = text.replace("№", " ").replace("#", " ")
    text = re.sub(r"[«»\"'`.,;:()\[\]{}—–-]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _tokens(text: str) -> set[str]:
    return {t for t in _norm(text).split() if t and t not in STOP and not t.isdigit()}


def _school_number(name: str) -> str | None:
    match = re.search(r"(?:№|#)\s*(\d{1,4})\b", name or "", flags=re.I)
    if match:
        return match.group(1)
    alias = ALIAS_NUMBER.get(_norm(name))
    if alias:
        return alias
    # «Курчатовская школа (1189)» и похожие
    match = re.search(r"\((\d{2,4})\)", name or "")
    if match:
        return match.group(1)
    return None


def _is_moscow(org: dict) -> bool:
    blob = f"{org.get('region') or ''} {org.get('city') or ''}".casefold().replace("ё", "е")
    return "москв" in blob


def _split_emails(raw: str) -> list[str]:
    parts = re.split(r"[·•;,|/]+", raw or "")
    out = []
    for part in parts:
        email = part.strip().casefold()
        if "@" in email and " " not in email:
            out.append(email)
    return out


def _pick_email(raw: str) -> tuple[str, list[str]]:
    emails = _split_emails(raw)
    if not emails:
        return "", []
    personal = []
    school = []
    for email in emails:
        local = email.split("@", 1)[0]
        if local.isdigit() or re.fullmatch(r"sch\d+", local) or re.fullmatch(r"school\d+", local):
            school.append(email)
        else:
            personal.append(email)
    ordered = personal + school
    return ordered[0], ordered[1:]


def _greeting(full_name: str) -> str:
    text = _personal_greeting(full_name, "")
    return text.rstrip(",").strip()


def _note_lines(km, reception: str, donation: str, extra_emails: list[str]) -> str:
    lines = ["Карандаш: школа в 10 км от Черноморского бульвара"]
    if km not in (None, ""):
        lines.append(f"расстояние ≈ {km} км")
    if reception:
        lines.append(f"приём: {reception}")
    if donation:
        lines.append(f"пожертвование: {donation}")
    if extra_emails:
        lines.append("другие почты: " + ", ".join(extra_emails))
    return "\n".join(lines)


def _load_rows(path: Path) -> list[dict]:
    book = load_workbook(path, data_only=True, read_only=True)
    sheet = book["Школы"] if "Школы" in book.sheetnames else book[book.sheetnames[0]]
    rows = list(sheet.iter_rows(values_only=True))
    book.close()
    # строка 3 (0-index) — заголовки; данные с 4
    out = []
    for row in rows[4:]:
        if not row or not row[1]:
            continue
        name = _clean(row[1])
        if not name:
            continue
        out.append(
            {
                "km": row[0],
                "name": name,
                "director": _clean(row[2]),
                "phone": _clean(row[3]),
                "email_raw": _clean(row[4]),
                "reception": _clean(row[5]),
                "address": _clean(row[6]),
                "donation": _clean(row[7]),
            }
        )
    return out


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\b\d{1,4}\b", text or ""))


def _has_internat(text: str) -> bool:
    return "интернат" in _norm(text)


def _compatible(item_name: str, org: dict) -> bool:
    blob = f"{org.get('name') or ''} {org.get('letter_name') or ''}"
    return _has_internat(item_name) == _has_internat(blob)


def _find_match(moscow: list[dict], item: dict) -> dict | None:
    number = _school_number(item["name"])
    name_n = _norm(item["name"])
    want = _tokens(item["name"])
    want_nums = _numbers(item["name"])

    if number:
        hits = []
        for org in moscow:
            if not _compatible(item["name"], org):
                continue
            blob = f"{org.get('name') or ''} {org.get('letter_name') or ''}"
            org_num = _school_number(blob)
            if org_num == number:
                hits.append(org)
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            scored = []
            for org in hits:
                have = _tokens(f"{org.get('name') or ''} {org.get('letter_name') or ''}")
                scored.append((len(want & have), org))
            scored.sort(key=lambda pair: pair[0], reverse=True)
            if scored and scored[0][0] > 0:
                return scored[0][1]
            return None

    # точное нормализованное имя / letter_name
    for org in moscow:
        if not _compatible(item["name"], org):
            continue
        names = {_norm(org.get("name") or ""), _norm(org.get("letter_name") or "")}
        names.discard("")
        if name_n and name_n in names:
            return org

    # токены: только если номер совпал или номеров нет ни у одной стороны
    if want:
        best = None
        best_score = 0
        for org in moscow:
            if not _compatible(item["name"], org):
                continue
            blob = f"{org.get('name') or ''} {org.get('letter_name') or ''}"
            have = _tokens(blob)
            have_nums = _numbers(blob)
            item_num = _school_number(item["name"])
            org_num = _school_number(blob)
            if item_num or org_num:
                if not item_num or not org_num or item_num != org_num:
                    continue
            elif want_nums and have_nums and want_nums.isdisjoint(have_nums):
                continue
            score = len(want & have)
            if score > best_score:
                best_score = score
                best = org
        # без номера требуем более жёсткое пересечение
        need = max(3, (len(want) + 1) // 2) if not _school_number(item["name"]) else max(1, (len(want) + 1) // 2)
        if best and best_score >= need:
            return best
    return None


def _fill_missing_org(org_id: int, item: dict, email: str, note: str) -> None:
    org = db.org_by_id(org_id)
    if not org:
        return
    fields = {}
    if not (org.get("address") or "").strip() and item["address"]:
        fields["address"] = item["address"]
    if not (org.get("phone") or "").strip() and item["phone"]:
        fields["phone"] = item["phone"]
    if not (org.get("region") or "").strip():
        fields["region"] = "Москва"
    if not (org.get("city") or "").strip():
        fields["city"] = "Москва"
    current_note = (org.get("note") or "").strip()
    if note and "Карандаш:" not in current_note:
        fields["note"] = f"{current_note}\n\n{note}".strip() if current_note else note
    if fields:
        db.update_org(org_id, fields)

    director = org.get("director") or {}
    person = {}
    if not (director.get("full_name") or "").strip() and item["director"]:
        person["full_name"] = item["director"]
        person["greeting"] = _greeting(item["director"])
    if not (director.get("email") or "").strip() and email:
        person["email"] = email
    if person:
        if "full_name" not in person and director.get("full_name"):
            person["full_name"] = director["full_name"]
        if "greeting" not in person and director.get("greeting"):
            person["greeting"] = director["greeting"]
        if "email" not in person and director.get("email"):
            person["email"] = director["email"]
        if "phone" not in person and director.get("phone"):
            person["phone"] = director["phone"]
        db.upsert_person(org_id, "Директор", person)


def main() -> int:
    path = next((p for p in SOURCE_CANDIDATES if p.exists()), None)
    if path is None:
        print("Не найден файл школы-рядом-директора.xlsx", file=sys.stderr)
        return 1

    db.init()
    rows = _load_rows(path)
    moscow = [org for org in db.schools("") if _is_moscow(org)]

    created = 0
    tagged = 0
    matched = 0
    for item in rows:
        email, extra = _pick_email(item["email_raw"])
        note = _note_lines(item["km"], item["reception"], item["donation"], extra)
        hit = _find_match(moscow, item)
        if hit:
            org_id = hit["id"]
            matched += 1
            _fill_missing_org(org_id, item, email, note)
        else:
            org_id = db.create_school(
                region="Москва",
                city="Москва",
                name=item["name"],
                address=item["address"],
                phone=item["phone"],
                note=note,
                director_name=item["director"],
                director_greeting=_greeting(item["director"]) if item["director"] else "",
                director_email=email,
            )
            created += 1
            fresh = db.org_by_id(org_id)
            if fresh:
                moscow.append(fresh)

        if db.add_org_tag(org_id, db.TAG_KARANDASH):
            tagged += 1

    total_tag = sum(1 for org in db.schools("") if db.TAG_KARANDASH in (org.get("tags") or []))
    print(
        f"Источник: {path}\n"
        f"Строк: {len(rows)}; совпало: {matched}; создано: {created}; "
        f"новых меток: {tagged}; всего с меткой «{db.TAG_KARANDASH}»: {total_tag}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
