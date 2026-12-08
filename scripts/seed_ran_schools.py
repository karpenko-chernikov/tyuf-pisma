#!/usr/bin/env python3
"""Импорт базовых школ РАН из data/ran_schools.json с меткой «школы РАН»."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import db  # noqa: E402
from app.mailings import _personal_greeting  # noqa: E402

SOURCE_CANDIDATES = [
    ROOT / "scripts" / "fixtures" / "ran_schools.json",
    ROOT / "data" / "ran_schools.json",
]
CONTACTS_CANDIDATES = [
    ROOT / "scripts" / "fixtures" / "ran_contacts.json",
    ROOT / "data" / "ran_contacts.json",
]

STOP = {
    "гбоу",
    "мбоу",
    "маоу",
    "моу",
    "мобу",
    "мбноу",
    "боу",
    "моау",
    "маноу",
    "чоу",
    "аноо",
    "фгбоу",
    "мауо",
    "аоу",
    "сош",
    "лицей",
    "гимназия",
    "школа",
    "школы",
    "имени",
    "им",
    "г",
    "город",
    "муниципальное",
    "бюджетное",
    "автономное",
    "общеобразовательное",
    "учреждение",
    "средняя",
    "специальная",
    "область",
    "край",
    "республика",
    "города",
    "городского",
    "округа",
    "образовательный",
    "центр",
}

# Явные совпадения с уже существующими карточками: n из списка РАН → org_id
HARD_MATCH = {
    48: 84,  # Лицей ИГУ
    70: 3,  # Инженерный лицей НГТУ
    71: 12,  # Гимназия № 1 Новосибирск
    72: 14,  # Горностай (основная карточка)
    89: 489,  # Политехническая гимназия Нижний Тагил
}

REGION_ALIASES = {
    "Кемеровская область": "Кемеровская область — Кузбасс",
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
    return {w for w in _norm(text).split() if w and w not in STOP and not w.isdigit()}


def _num(text: str) -> str:
    m = re.search(r"(?:№|#)?\s*(\d+)", text or "")
    return m.group(1) if m else ""


def _region_key(region: str) -> str:
    r = _norm(region)
    r = r.replace("кемеровская область кузбасс", "кемеровская область")
    return r


def _canonical_region(region: str, known: set[str]) -> str:
    region = _clean(region)
    if region in known:
        return region
    alias = REGION_ALIASES.get(region)
    if alias and alias in known:
        return alias
    # soft: same key
    key = _region_key(region)
    for item in known:
        if _region_key(item) == key:
            return item
    return REGION_ALIASES.get(region, region)


def _letter_name(name: str) -> str:
    text = _clean(name)
    text = re.sub(r"^(МБОУ|МАОУ|МОУ|МОБУ|МБНОУ|БОУ|ГБОУ|МОАУ|МАНОУ|ЧОУ|АНОО|ФГБОУ|МАУО|АОУ)\s+", "", text)
    return text.strip() or name


def _note(urls: list[str]) -> str:
    parts = ["Базовая школа РАН (edu.gov.ru/activity/main_activities/ran_schools)"]
    for url in urls or []:
        url = _clean(url)
        if url:
            parts.append(f"сайт: {url}")
    return "; ".join(parts)


def _score(entry: dict, org: dict) -> int:
    en = _num(entry["name"])
    on = _num(org.get("name") or "")
    et = _tokens(entry["name"])
    ot = _tokens(org.get("name") or "")
    score = 0
    if en and on and en == on:
        score += 5
    inter = len(et & ot)
    score += inter * 2
    if _norm(entry.get("city") or "") and _norm(entry.get("city") or "") == _norm(org.get("city") or ""):
        score += 2
    if _region_key(entry.get("region") or "") and _region_key(entry.get("region") or "") == _region_key(
        org.get("region") or ""
    ):
        score += 1
    # distinctive long tokens
    for tok in et:
        if len(tok) >= 6 and tok in ot:
            score += 1
    return score


def _find_match(entry: dict, orgs: list[dict], *, used: set[int] | None = None) -> dict | None:
    used = used or set()
    n = int(entry.get("n") or 0)
    if n in HARD_MATCH:
        wanted = HARD_MATCH[n]
        hit = next((o for o in orgs if o["id"] == wanted and o["id"] not in used), None)
        if hit:
            return hit

    ec = _norm(entry.get("city") or "")
    ename = _norm(entry.get("name") or "")
    # точное совпадение город + имя (главная защита от дублей при повторном импорте)
    if ename:
        for org in orgs:
            if org["id"] in used:
                continue
            if _norm(org.get("name") or "") == ename and (
                not ec or _norm(org.get("city") or "") == ec or not _norm(org.get("city") or "")
            ):
                return org

    cands = []
    er = _region_key(entry.get("region") or "")
    en = _num(entry.get("name") or "")
    et = _tokens(entry.get("name") or "")
    for org in orgs:
        if org["id"] in used:
            continue
        org_city = _norm(org.get("city") or "")
        # номерные школы без общего отличительного слова — только тот же город
        if ec and org_city and ec != org_city:
            distinctive = {t for t in et if len(t) >= 6} - {en}
            ot = _tokens(org.get("name") or "")
            if not (distinctive & ot):
                continue
        if er and _region_key(org.get("region") or "") and _region_key(org.get("region") or "") != er:
            if not ec or org_city != ec:
                continue
        score = _score(entry, org)
        if score >= 6:
            cands.append((score, org))
    if not cands:
        return None
    cands.sort(key=lambda x: -x[0])
    best_score, best = cands[0]
    if len(cands) > 1 and cands[1][0] == best_score:
        ot = _tokens(best.get("name") or "")
        if len(et & ot) < 1 and not any(len(t) >= 6 and t in ot for t in et):
            return None
    return best


def _fill_missing(org_id: int, entry: dict, region: str, contact: dict | None = None) -> None:
    org = db.org_by_id(org_id)
    if not org:
        return
    contact = contact or {}
    fields = {}
    if not (org.get("region") or "").strip() and region:
        fields["region"] = region
    if not (org.get("city") or "").strip() and entry.get("city"):
        fields["city"] = entry["city"]
    letter = _clean(contact.get("letter_name")) or _letter_name(entry["name"])
    if not (org.get("letter_name") or "").strip() and letter:
        fields["letter_name"] = letter
    if not (org.get("phone") or "").strip() and _clean(contact.get("phone")):
        fields["phone"] = _clean(contact.get("phone"))
    if not (org.get("address") or "").strip() and _clean(contact.get("address")):
        fields["address"] = _clean(contact.get("address"))
    note = _note(entry.get("urls") or contact.get("urls") or [])
    current = (org.get("note") or "").strip()
    if "Базовая школа РАН" not in current:
        fields["note"] = f"{current}\n\n{note}".strip() if current else note
    if fields:
        db.update_org(org_id, fields)

    director = org.get("director") or {}
    person = {}
    fio = _clean(contact.get("director"))
    email = _clean(contact.get("email"))
    if fio and not (director.get("full_name") or "").strip():
        person["full_name"] = fio
        person["greeting"] = _personal_greeting(fio, "")
    if email and not (director.get("email") or "").strip():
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
    source = next((p for p in SOURCE_CANDIDATES if p.exists()), None)
    if source is None:
        print("Нет файла ran_schools.json", file=sys.stderr)
        return 1
    contacts_path = next((p for p in CONTACTS_CANDIDATES if p.exists()), None)
    contacts_by_n: dict[int, dict] = {}
    if contacts_path:
        for row in json.loads(contacts_path.read_text(encoding="utf-8")):
            try:
                contacts_by_n[int(row["n"])] = row
            except (KeyError, TypeError, ValueError):
                continue

    db.init()
    entries = json.loads(source.read_text(encoding="utf-8"))
    schools = db.schools("")
    known_regions = set(db.all_regions()) | {e.get("region") or "" for e in entries}

    created = matched = tagged = filled = 0
    used: set[int] = set()
    for entry in entries:
        region = _canonical_region(entry.get("region") or "", known_regions)
        contact = contacts_by_n.get(int(entry.get("n") or 0))
        hit = _find_match(entry, schools, used=used)
        if hit:
            org_id = hit["id"]
            matched += 1
            before = db.org_by_id(org_id)
            _fill_missing(org_id, entry, region, contact)
            after = db.org_by_id(org_id)
            if before and after and (
                (before.get("phone") or "") != (after.get("phone") or "")
                or (before.get("address") or "") != (after.get("address") or "")
                or ((before.get("director") or {}).get("full_name") or "")
                != ((after.get("director") or {}).get("full_name") or "")
                or ((before.get("director") or {}).get("email") or "")
                != ((after.get("director") or {}).get("email") or "")
            ):
                filled += 1
        else:
            org_id = db.create_school(
                region=region,
                city=_clean(entry.get("city")),
                name=_clean(entry.get("name")),
                letter_name=_clean((contact or {}).get("letter_name")) or _letter_name(entry.get("name") or ""),
                phone=_clean((contact or {}).get("phone")),
                address=_clean((contact or {}).get("address")),
                note=_note(entry.get("urls") or (contact or {}).get("urls") or []),
                director_name=_clean((contact or {}).get("director")),
                director_greeting=_personal_greeting(_clean((contact or {}).get("director")), "")
                if _clean((contact or {}).get("director"))
                else "",
                director_email=_clean((contact or {}).get("email")),
            )
            created += 1
            filled += 1
            fresh = db.org_by_id(org_id)
            if fresh:
                schools.append(fresh)

        used.add(org_id)
        if db.add_org_tag(org_id, db.TAG_RAN):
            tagged += 1

    total = sum(1 for org in db.schools("") if db.TAG_RAN in (org.get("tags") or []))
    print(
        f"Источник: {source}\n"
        f"Контакты: {contacts_path or '—'}\n"
        f"Строк: {len(entries)}; совпало: {matched}; создано: {created}; "
        f"дополнено: {filled}; новых меток: {tagged}; всего с целью «{db.TAG_RAN}»: {total}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
