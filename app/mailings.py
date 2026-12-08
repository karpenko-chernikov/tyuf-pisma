"""Рассылки: кампания → письма → история событий."""

from __future__ import annotations

import zipfile
from datetime import datetime
from pathlib import Path

from app import db
from app import pdf_letters

MAILINGS_DIR = db.DATA / "mailings"

# Жизненный цикл письма в рассылке:
#   нет PDF → к отправке → отправлено
#                 ↘ не ушло (SMTP) — можно слать снова
#          ↘ ошибка PDF
STATUS_LABEL = {
    "new": "нет PDF",
    "ready": "к отправке",
    "sent": "отправлено",
    "failed": "не ушло",
    "replied": "есть ответ",
    "error": "ошибка PDF",
}

STATUS_HINT = {
    "new": "PDF ещё не собран — нажмите «Создать письма с подстановкой».",
    "ready": "PDF есть, письмо ждёт отправки с сайта.",
    "sent": "Письмо уже ушло. Повторная «Отправить с сайта» его пропустит.",
    "failed": "Отправка не удалась (SMTP). Можно нажать «Отправить с сайта» ещё раз.",
    "replied": "На письмо уже есть ответ.",
    "error": "Не удалось собрать PDF — смотрите историю письма, затем соберите снова.",
}

# Что попадает под кнопку «Отправить с сайта»
SENDABLE_STATUSES = frozenset({"ready", "failed"})
# Уже закрыты — не трогаем
DONE_STATUSES = frozenset({"sent", "replied"})


def normalize_letter_status(item: dict, *, persist: bool = False) -> dict:
    """Старые записи: error + текст SMTP → failed."""
    status = item.get("status") or "new"
    err = (item.get("error") or "").strip()
    if status == "error" and err.lower().startswith("ошибка отправки"):
        status = "failed"
        if persist and item.get("id"):
            with db.connect() as conn:
                conn.execute(
                    "UPDATE mailing_letters SET status = 'failed' WHERE id = ? AND status = 'error'",
                    (item["id"],),
                )
    item["status"] = status
    item["status_label"] = STATUS_LABEL.get(status, status)
    item["status_hint"] = STATUS_HINT.get(status, "")
    return item


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _dir(mailing_id: int) -> Path:
    path = MAILINGS_DIR / str(mailing_id)
    path.mkdir(parents=True, exist_ok=True)
    (path / "letters").mkdir(exist_ok=True)
    return path


def init_tables(conn):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS mailings (
          id INTEGER PRIMARY KEY,
          title TEXT NOT NULL,
          letter_date TEXT NOT NULL DEFAULT '',
          out_prefix TEXT NOT NULL DEFAULT '',
          mode TEXT NOT NULL DEFAULT 'html',
          letter_html TEXT NOT NULL DEFAULT '',
          template_name TEXT NOT NULL DEFAULT '',
          annex_name TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL,
          created_by TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS mailing_letters (
          id INTEGER PRIMARY KEY,
          mailing_id INTEGER NOT NULL REFERENCES mailings(id) ON DELETE CASCADE,
          org_id INTEGER NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
          out_no TEXT NOT NULL DEFAULT '',
          org_name TEXT NOT NULL DEFAULT '',
          org_kind TEXT NOT NULL DEFAULT '',
          city TEXT NOT NULL DEFAULT '',
          region TEXT NOT NULL DEFAULT '',
          email TEXT NOT NULL DEFAULT '',
          person_name TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL DEFAULT 'new',
          pdf_name TEXT NOT NULL DEFAULT '',
          error TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL,
          UNIQUE(mailing_id, org_id)
        );
        CREATE TABLE IF NOT EXISTS mailing_events (
          id INTEGER PRIMARY KEY,
          letter_id INTEGER NOT NULL REFERENCES mailing_letters(id) ON DELETE CASCADE,
          at TEXT NOT NULL,
          kind TEXT NOT NULL,
          detail TEXT NOT NULL DEFAULT '',
          by_user TEXT NOT NULL DEFAULT ''
        );
        """
    )
    cols = {row[1] for row in conn.execute("PRAGMA table_info(mailings)")}
    alters = {
        "email_account_id": "ALTER TABLE mailings ADD COLUMN email_account_id INTEGER NOT NULL DEFAULT 0",
        "email_subject": "ALTER TABLE mailings ADD COLUMN email_subject TEXT NOT NULL DEFAULT ''",
        "email_body": "ALTER TABLE mailings ADD COLUMN email_body TEXT NOT NULL DEFAULT ''",
        "email_attach": "ALTER TABLE mailings ADD COLUMN email_attach INTEGER NOT NULL DEFAULT 1",
    }
    for name, sql in alters.items():
        if name not in cols:
            conn.execute(sql)


def list_mailings():
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT m.*,
              (SELECT COUNT(*) FROM mailing_letters l WHERE l.mailing_id = m.id) AS letters,
              (SELECT COUNT(*) FROM mailing_letters l WHERE l.mailing_id = m.id AND l.status = 'ready') AS ready,
              (SELECT COUNT(*) FROM mailing_letters l WHERE l.mailing_id = m.id AND l.status = 'sent') AS sent,
              (SELECT COUNT(*) FROM mailing_letters l WHERE l.mailing_id = m.id AND l.status = 'replied') AS replied
            FROM mailings m
            ORDER BY m.id DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def get_mailing(mailing_id: int):
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM mailings WHERE id = ?", (mailing_id,)).fetchone()
    return dict(row) if row else None


def create_mailing(*, title: str, letter_date: str, mode: str, letter_html: str, user_name: str):
    from app import outbound

    title = (title or "").strip() or "Без названия"
    mode = mode if mode in {"html", "pdf"} else "html"
    html = (letter_html or "").strip() or pdf_letters.DEFAULT_LETTER_HTML
    with db.connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO mailings (
              title, letter_date, mode, letter_html, created_at, created_by,
              email_subject, email_body, email_attach
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                title,
                letter_date.strip(),
                mode,
                html,
                _now(),
                user_name or "",
                outbound.DEFAULT_EMAIL_SUBJECT,
                outbound.DEFAULT_EMAIL_BODY,
            ),
        )
        mailing_id = cur.lastrowid
        db.log_activity(
            by_user=user_name or "",
            kind="mailing_create",
            detail=f"«{title}» · режим {mode}",
            href=f"/mailings/{mailing_id}",
            conn=conn,
        )
    _dir(mailing_id)
    return mailing_id


def delete_mailing(mailing_id: int, user_name: str = "") -> bool:
    mailing = get_mailing(mailing_id)
    if mailing is None:
        return False
    title = mailing.get("title") or f"#{mailing_id}"
    with db.connect() as conn:
        letter_ids = [
            row["id"]
            for row in conn.execute(
                "SELECT id FROM mailing_letters WHERE mailing_id = ?", (mailing_id,)
            )
        ]
        if letter_ids:
            placeholders = ",".join("?" * len(letter_ids))
            conn.execute(
                f"DELETE FROM mailing_events WHERE letter_id IN ({placeholders})",
                letter_ids,
            )
        conn.execute("DELETE FROM mailing_letters WHERE mailing_id = ?", (mailing_id,))
        conn.execute("DELETE FROM mailings WHERE id = ?", (mailing_id,))
        db.log_activity(
            by_user=user_name,
            kind="mailing_delete",
            detail=f"«{title}» · писем было {len(letter_ids)}",
            href="/mailings",
            conn=conn,
        )
    folder = MAILINGS_DIR / str(mailing_id)
    if folder.exists():
        import shutil

        shutil.rmtree(folder, ignore_errors=True)
    return True


def clear_template(mailing_id: int) -> None:
    """Убрать PDF-шаблон, чтобы снова можно было собирать из HTML."""
    path = template_path(mailing_id)
    path.unlink(missing_ok=True)
    meta = template_meta_path(mailing_id)
    meta.unlink(missing_ok=True)
    with db.connect() as conn:
        conn.execute(
            "UPDATE mailings SET template_name = '', mode = 'html' WHERE id = ?",
            (mailing_id,),
        )


def template_meta_path(mailing_id: int) -> Path:
    return _dir(mailing_id) / "template.sha256"


def template_fingerprint(mailing_id: int) -> dict:
    """Что реально лежит на диске как шаблон — для UI и проверки загрузки."""
    path = template_path(mailing_id)
    if not path.exists():
        return {"exists": False, "size": 0, "sha256": "", "mtime": 0}
    raw = path.read_bytes()
    import hashlib

    return {
        "exists": True,
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "sha12": hashlib.sha256(raw).hexdigest()[:12],
        "mtime": int(path.stat().st_mtime),
    }


def save_upload(mailing_id: int, kind: str, filename: str, data: bytes) -> dict:
    """Сохранить upload. PDF с {{полями}} всегда становится template + mode=pdf."""
    import hashlib
    from app import pdf_letters

    folder = _dir(mailing_id)
    folder.mkdir(parents=True, exist_ok=True)
    # Если в «приложение» положили шаблон с {{полями}} — это шаблон письма.
    if kind == "annex" and pdf_letters.pdf_bytes_has_placeholders(data):
        kind = "template"
    safe = "template.pdf" if kind == "template" else "annex.pdf"
    path = folder / safe
    # Пишем через временный файл + replace — не оставляем полубитый/старый PDF.
    tmp = folder / (safe + ".uploading")
    tmp.write_bytes(data)
    tmp.replace(path)
    digest = hashlib.sha256(data).hexdigest()
    if path.read_bytes() != data:
        raise RuntimeError("Шаблон на диске не совпал с загруженным файлом")
    info = {
        "kind": kind,
        "path": path,
        "mode": None,
        "annex_refreshed": False,
        "size": len(data),
        "sha256": digest,
        "sha12": digest[:12],
    }
    with db.connect() as conn:
        if kind == "template":
            template_meta_path(mailing_id).write_text(digest + "\n", encoding="utf-8")
            # имя файла + короткий хэш — на экране сразу видно, что файл новый
            stored_name = f"{filename or safe} · {digest[:12]}"
            conn.execute(
                "UPDATE mailings SET template_name = ?, mode = 'pdf' WHERE id = ?",
                (stored_name, mailing_id),
            )
            info["mode"] = "pdf"
            annex = folder / "annex.pdf"
            # Пересобрать приложения из нового шаблона, если они внутри.
            if pdf_letters.first_annex_page(path) is not None:
                scraped = pdf_letters.extract_annex_pages(path, annex)
                if scraped and scraped.exists():
                    conn.execute(
                        "UPDATE mailings SET annex_name = ? WHERE id = ?",
                        (f"приложения из {filename or safe}", mailing_id),
                    )
                    info["annex_refreshed"] = True
            else:
                # Одностраничный шаблон письма — старый annex от ТЮФ и т.п. снести,
                # иначе к новому письму прилипнут чужие приложения.
                if annex.exists():
                    annex.unlink()
                conn.execute(
                    "UPDATE mailings SET annex_name = '' WHERE id = ?",
                    (mailing_id,),
                )
            # Старые письма с прошлым макетом — снести PDF, иначе в превью «старый».
            letters_dir = folder / "letters"
            if letters_dir.exists():
                for old in letters_dir.glob("*.pdf"):
                    old.unlink(missing_ok=True)
        else:
            conn.execute(
                "UPDATE mailings SET annex_name = ? WHERE id = ?",
                (filename or safe, mailing_id),
            )
    return info


def update_mailing(mailing_id: int, **fields):
    allowed = {
        "title",
        "letter_date",
        "mode",
        "letter_html",
        "email_account_id",
        "email_subject",
        "email_body",
        "email_attach",
    }
    parts = []
    values = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        parts.append(f"{key} = ?")
        values.append(value)
    if not parts:
        return
    values.append(mailing_id)
    with db.connect() as conn:
        conn.execute(f"UPDATE mailings SET {', '.join(parts)} WHERE id = ?", values)


def template_path(mailing_id: int) -> Path:
    return _dir(mailing_id) / "template.pdf"


def annex_path(mailing_id: int) -> Path:
    return _dir(mailing_id) / "annex.pdf"


def letter_pdf_path(mailing_id: int, letter_id: int) -> Path:
    return _dir(mailing_id) / "letters" / f"{letter_id}.pdf"


def letters_for(mailing_id: int):
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM mailing_letters
            WHERE mailing_id = ?
            ORDER BY region COLLATE NOCASE, city COLLATE NOCASE, org_name COLLATE NOCASE, id
            """,
            (mailing_id,),
        ).fetchall()
    out = []
    for row in rows:
        out.append(normalize_letter_status(dict(row), persist=True))
    return out


def get_letter(letter_id: int):
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM mailing_letters WHERE id = ?", (letter_id,)).fetchone()
    if not row:
        return None
    return normalize_letter_status(dict(row), persist=True)


def status_counts(letters: list[dict]) -> dict:
    counts = {key: 0 for key in STATUS_LABEL}
    for row in letters:
        key = row.get("status") or "new"
        if key not in counts:
            counts[key] = 0
        counts[key] += 1
    counts["total"] = len(letters)
    counts["queue"] = counts.get("ready", 0) + counts.get("failed", 0)
    counts["done"] = counts.get("sent", 0) + counts.get("replied", 0)
    return counts


def events_for(letter_id: int):
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM mailing_events WHERE letter_id = ? ORDER BY id",
            (letter_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def history_for_org(org_id: int) -> list[dict]:
    """Все письма по организации во всех рассылках + последнее событие."""
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT l.*,
                   m.title AS mailing_title,
                   m.letter_date AS mailing_date,
                   (
                     SELECT e.at || ' · ' || e.kind || CASE WHEN e.detail != '' THEN ': ' || e.detail ELSE '' END
                     FROM mailing_events e
                     WHERE e.letter_id = l.id
                     ORDER BY e.id DESC
                     LIMIT 1
                   ) AS last_event
            FROM mailing_letters l
            JOIN mailings m ON m.id = l.mailing_id
            WHERE l.org_id = ?
            ORDER BY l.id DESC
            """,
            (org_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def org_mailings_index() -> dict[int, list[dict]]:
    """org_id → [{id, title}, ...] по участию в рассылках (без дублей title)."""
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT l.org_id AS org_id, m.id AS mailing_id, m.title AS title
            FROM mailing_letters l
            JOIN mailings m ON m.id = l.mailing_id
            ORDER BY m.id DESC
            """
        ).fetchall()
    out: dict[int, list[dict]] = {}
    seen: dict[int, set[int]] = {}
    for row in rows:
        oid = int(row["org_id"])
        mid = int(row["mailing_id"])
        if mid in seen.setdefault(oid, set()):
            continue
        seen[oid].add(mid)
        out.setdefault(oid, []).append({"id": mid, "title": row["title"] or f"#{mid}"})
    return out


def all_mailing_options() -> list[dict]:
    """Список рассылок для фильтра: [{id, title, count}]."""
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT m.id AS id, m.title AS title,
                   COUNT(DISTINCT l.org_id) AS org_count
            FROM mailings m
            LEFT JOIN mailing_letters l ON l.mailing_id = m.id
            GROUP BY m.id
            ORDER BY m.id DESC
            """
        ).fetchall()
    return [
        {"id": int(row["id"]), "title": row["title"] or f"#{row['id']}", "count": int(row["org_count"] or 0)}
        for row in rows
    ]


def _add_event(conn, letter_id: int, kind: str, detail: str = "", by_user: str = ""):
    conn.execute(
        "INSERT INTO mailing_events (letter_id, at, kind, detail, by_user) VALUES (?, ?, ?, ?, ?)",
        (letter_id, _now(), kind, detail, by_user),
    )


def _role_rank(role: str) -> int:
    """Меньше = лучше для адресата письма."""
    r = (role or "").casefold()
    if r == "директор" or r.startswith("директор "):
        return 0
    if "и.о. директора" in r or "исполняющ" in r and "директор" in r:
        return 1
    if r == "руководитель" or "руководитель центра" in r or "руководитель регионального" in r:
        return 2
    if "директор" in r:
        return 3
    if "руководител" in r:
        return 4
    return 50


def _contact_for_org(org: dict) -> tuple[str, str, str]:
    people = org.get("people") or []
    named = [p for p in people if (p.get("full_name") or "").strip()]
    if org.get("kind") == db.KIND_SCHOOL:
        director = next((p for p in named if p.get("role") == "Директор"), None)
        coach = next((p for p in named if p.get("role") == "Руководитель"), None)
        person = director or coach or (named[0] if named else None) or (people[0] if people else None)
    else:
        # центр: лучший по роли среди людей с ФИО
        named_sorted = sorted(named, key=lambda p: (_role_rank(p.get("role") or ""), p.get("id") or 0))
        person = (named_sorted[0] if named_sorted else None) or (people[0] if people else None)
    if not person:
        return "", "", ""
    return person.get("full_name") or "", person.get("email") or "", person.get("greeting") or ""


def _short_addressee(full_name: str) -> str:
    parts = [p for p in (full_name or "").replace("ё", "е").split() if p]
    if len(parts) >= 3:
        return f"{parts[1][0]}. {parts[2][0]}. {parts[0]}"
    if len(parts) == 2:
        return f"{parts[1][0]}. {parts[0]}"
    return full_name or ""


def _name_patronymic(full_name: str) -> str:
    parts = [p for p in (full_name or "").split() if p]
    if len(parts) >= 3:
        return f"{parts[1]} {parts[2]}"
    if len(parts) == 2:
        return parts[1]
    return full_name or ""


def _is_female_name(full_name: str, stored_greeting: str = "") -> bool:
    g = (stored_greeting or "").strip().casefold()
    if g.startswith("уважаемая"):
        return True
    if g.startswith("уважаемый"):
        return False
    parts = [p for p in (full_name or "").replace("ё", "е").split() if p]
    if len(parts) >= 3:
        patronymic = parts[2].casefold()
        if patronymic.endswith(("овна", "евна", "ична", "инична")):
            return True
        if patronymic.endswith(("ович", "евич", "ич")):
            return False
    if parts:
        first = parts[1].casefold() if len(parts) >= 2 else parts[0].casefold()
        if first.endswith(("а", "я")) and not first.endswith(("илья", "никита", "кузьма", "лука", "фома")):
            return True
    return False


def _dative_surname(surname: str, female: bool) -> str:
    """Дательный падеж русской фамилии (типовые школьные ФИО)."""
    if not surname:
        return ""
    s = surname.strip()
    low = s.casefold().replace("ё", "е")
    # неизменяемые / иностранные
    if low.endswith(("ко", "енко", "дзе", "швили", "ия", "юк", "ук", "ян", "янц")):
        return s
    if female:
        if low.endswith(("ова", "ева", "ина", "ына")):
            return s[:-1] + "ой"  # Машкова → Машковой
        if low.endswith("ая"):
            return s[:-2] + "ой"  # Донская → Донской
        if low.endswith("яя"):
            return s[:-2] + "ей"
        if low.endswith("я"):
            return s[:-1] + "е"
        if low.endswith("а"):
            return s[:-1] + "е"
        return s
    # мужской
    if low.endswith(("ов", "ев", "ин", "ын")):
        return s + "у"
    if low.endswith(("ский", "цкий", "ской", "цкой")):
        return s[:-2] + "ому"
    if low.endswith(("ий", "ый", "ой")):
        return s[:-2] + "ому"
    if low.endswith("ь"):
        return s[:-1] + "ю"
    return s


def _short_addressee_dative(full_name: str, stored_greeting: str = "") -> str:
    """«М. Г. Машковой» / «И. И. Иванову» — инициалы + фамилия в дательном."""
    parts = [p for p in (full_name or "").replace("ё", "е").split() if p]
    if not parts:
        return ""
    female = _is_female_name(full_name, stored_greeting)
    surname = _dative_surname(parts[0], female)
    if len(parts) >= 3:
        return f"{parts[1][0]}. {parts[2][0]}. {surname}"
    if len(parts) == 2:
        return f"{parts[1][0]}. {surname}"
    return surname


def _personal_greeting(full_name: str, stored_greeting: str = "", *, kind: str = "") -> str:
    stored = (stored_greeting or "").strip()
    if stored:
        # в письме после обращения обычно запятая
        if stored.endswith("!"):
            stored = stored[:-1].rstrip() + ","
        elif not stored.endswith(","):
            stored = stored.rstrip(".") + ","
        return stored
    address = _name_patronymic(full_name).strip()
    if not address:
        if kind == db.KIND_CENTER:
            return "Уважаемый руководитель центра,"
        return "Уважаемые коллеги!"
    word = "Уважаемая" if _is_female_name(full_name, stored_greeting) else "Уважаемый"
    return f"{word} {address},"


def _center_role_line(org: dict, school: str) -> str:
    """Шапка центра: «Директору/Руководителю …», без сырого «Контакт …»."""
    people = org.get("people") or []
    named = [p for p in people if (p.get("full_name") or "").strip()]
    named.sort(key=lambda p: _role_rank(p.get("role") or ""))
    role = (named[0].get("role") if named else "") or ""
    if not role and people:
        role = (people[0].get("role") or "").strip()
    rank = _role_rank(role)
    # 0–1 директор / и.о.; 2+ руководитель (и всё остальное по умолчанию)
    title = "Директору" if rank <= 1 else "Руководителю"
    return f"{title} {school}".strip() if school else title


def build_fields(mailing: dict, org: dict) -> dict:
    person_name, email, stored_greeting = _contact_for_org(org)
    # в приглашении — полное официальное название; «название для письма» — только если основного нет
    school = (org.get("name") or "").strip() or (org.get("letter_name") or "").strip()
    if org.get("kind") == db.KIND_SCHOOL:
        role_line = f"Директору {school}" if school else "Директору"
    else:
        role_line = _center_role_line(org, school)
    # в шапке — инициалы + фамилия в дательном («М. Г. Машковой»)
    addressee = _short_addressee_dative(person_name, stored_greeting)
    greeting = _personal_greeting(person_name, stored_greeting, kind=org.get("kind") or "")
    city = org.get("city") or ""
    if city and not city.lower().startswith("г"):
        city = f"г. {city}"
    address = (org.get("address") or "").strip()
    email = (email or "").strip()
    # без пустых строк: иначе между «Директору…» и почтой появляется дыра
    head_right = "<br/>".join(
        part for part in (addressee, role_line, address, email) if part
    )
    teams = ", ".join(t.get("name") or "" for t in (org.get("teams") or []) if t.get("name"))
    return {
        "school": school,
        "city": city,
        "address": address,
        "email": email,
        "phone": org.get("phone") or "",
        "director": person_name,
        "addressee": addressee,
        "role_line": role_line,
        "head_right": head_right,
        "greeting": greeting,
        "date": mailing.get("letter_date") or "",
        "region": org.get("region") or "",
        "teams": teams,
    }


def add_recipients(mailing_id: int, org_ids: list[int], user_name: str = "") -> int:
    mailing = get_mailing(mailing_id)
    if not mailing:
        return 0
    added = 0
    graph = {org["id"]: org for org in db._graph(db.KIND_SCHOOL) + db._graph(db.KIND_CENTER)}
    with db.connect() as conn:
        have = {
            row["org_id"]
            for row in conn.execute(
                "SELECT org_id FROM mailing_letters WHERE mailing_id = ?", (mailing_id,)
            )
        }
        for org_id in org_ids:
            if org_id in have:
                continue
            org = graph.get(org_id)
            if not org:
                continue
            person_name, email, _ = _contact_for_org(org)
            cur = conn.execute(
                """
                INSERT INTO mailing_letters (
                  mailing_id, org_id, org_name, org_kind, city, region,
                  email, person_name, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'new', ?)
                """,
                (
                    mailing_id,
                    org_id,
                    org.get("name") or "",
                    org.get("kind") or "",
                    org.get("city") or "",
                    org.get("region") or "",
                    email,
                    person_name,
                    _now(),
                ),
            )
            _add_event(conn, cur.lastrowid, "created", "Добавлено в рассылку", user_name)
            added += 1
            have.add(org_id)
    if added:
        db.log_activity(
            by_user=user_name,
            kind="mailing_add",
            detail=f"«{mailing.get('title') or mailing_id}» · +{added}",
            href=f"/mailings/{mailing_id}",
        )
    return added


def remove_letter(letter_id: int, user_name: str = ""):
    letter = get_letter(letter_id)
    if not letter:
        return
    pdf = letter_pdf_path(letter["mailing_id"], letter_id)
    with db.connect() as conn:
        conn.execute("DELETE FROM mailing_letters WHERE id = ?", (letter_id,))
        db.log_activity(
            by_user=user_name,
            kind="letter_delete",
            detail=f"«{letter.get('org_name') or letter_id}» · рассылка #{letter['mailing_id']}",
            href=f"/mailings/{letter['mailing_id']}",
            conn=conn,
        )
    pdf.unlink(missing_ok=True)


def generate_letters(mailing_id: int, user_name: str = "", only_ids: list[int] | None = None) -> dict:
    mailing = get_mailing(mailing_id)
    if not mailing:
        return {"ok": 0, "fail": 0, "error": "Рассылка не найдена"}
    graph = {org["id"]: org for org in db._graph(db.KIND_SCHOOL) + db._graph(db.KIND_CENTER)}
    letters = letters_for(mailing_id)
    if only_ids is not None:
        wanted = set(only_ids)
        letters = [row for row in letters if row["id"] in wanted]
    tpl = template_path(mailing_id)
    annex = annex_path(mailing_id)
    # Жёсткое правило: если на диске есть template.pdf — письмо ТОЛЬКО из него.
    # Иначе снова всплывал старый HTML/ТЮФ поверх нового загруженного файла.
    if tpl.exists():
        mode = "pdf"
        if (mailing.get("mode") or "") != "pdf":
            update_mailing(mailing_id, mode="pdf")
            mailing["mode"] = "pdf"
    else:
        mode = mailing.get("mode") or "html"
    letter_html = mailing.get("letter_html") or ""
    # HTML нужен и в PDF-режиме: длинное {{school}} уходит в HTML-сборку
    synced = pdf_letters.sync_letter_chrome(letter_html)
    center_n = sum(1 for row in letters if row.get("org_kind") == db.KIND_CENTER)
    school_n = sum(1 for row in letters if row.get("org_kind") == db.KIND_SCHOOL)
    if (
        center_n
        and school_n == 0
        and "направить настоящее письмо" not in (synced or "")
        and "{{school}}" in (synced or "")
    ):
        synced = pdf_letters.CENTER_LETTER_HTML
    if synced != letter_html:
        update_mailing(mailing_id, letter_html=synced)
        mailing["letter_html"] = synced
        letter_html = synced
    ok = fail = 0
    for row in letters:
        org = graph.get(row["org_id"])
        if not org:
            fail += 1
            continue
        data = build_fields(mailing, org)
        pdf = letter_pdf_path(mailing_id, row["id"])
        result = pdf_letters.build_letter_pdf(
            dst=pdf,
            data=data,
            mode=mode,
            html_template=letter_html,
            template_pdf=tpl if tpl.exists() else None,
            annex_pdf=annex if annex.exists() else None,
        )
        with db.connect() as conn:
            if result.get("ok"):
                # Уже отправленные не откатываем в «PDF готов» — иначе путаница в таблице.
                prev = row.get("status") or ""
                next_status = prev if prev in {"sent", "replied"} else "ready"
                conn.execute(
                    "UPDATE mailing_letters SET status = ?, pdf_name = ?, email = ?, person_name = ?, error = '' WHERE id = ?",
                    (next_status, pdf.name, data.get("email") or "", data.get("director") or "", row["id"]),
                )
                note = "PDF собран"
                if prev in {"sent", "replied"}:
                    note += " (статус отправки сохранён)"
                if result.get("missing"):
                    note += "; не найдены поля: " + ", ".join(result["missing"])
                _add_event(conn, row["id"], "generated", note, user_name)
                ok += 1
            else:
                conn.execute(
                    "UPDATE mailing_letters SET status = 'error', error = ? WHERE id = ?",
                    (result.get("error") or "Не удалось собрать PDF", row["id"]),
                )
                _add_event(conn, row["id"], "error", result.get("error") or "", user_name)
                fail += 1
    if ok or fail:
        db.log_activity(
            by_user=user_name,
            kind="mailing_generate",
            detail=f"«{mailing.get('title') or mailing_id}» · готово {ok}, ошибок {fail}",
            href=f"/mailings/{mailing_id}",
        )
    return {"ok": ok, "fail": fail, "error": ""}


def mark_sent(letter_id: int, user_name: str = "", detail: str = ""):
    letter = get_letter(letter_id)
    with db.connect() as conn:
        conn.execute(
            "UPDATE mailing_letters SET status = 'sent', error = '' WHERE id = ?",
            (letter_id,),
        )
        _add_event(conn, letter_id, "sent", detail or "Отмечено как отправленное", user_name)
    if letter:
        db.log_activity(
            by_user=user_name,
            kind="letter_sent",
            detail=f"«{letter.get('org_name') or letter_id}»",
            href=f"/mailings/{letter['mailing_id']}/letters/{letter_id}",
        )


def mark_reply(letter_id: int, detail: str, user_name: str = ""):
    letter = get_letter(letter_id)
    note = (detail or "").strip()
    with db.connect() as conn:
        conn.execute("UPDATE mailing_letters SET status = 'replied' WHERE id = ?", (letter_id,))
        _add_event(conn, letter_id, "replied", note, user_name)
    if letter:
        tail = f": {note}" if note else ""
        db.log_activity(
            by_user=user_name,
            kind="letter_reply",
            detail=f"«{letter.get('org_name') or letter_id}»{tail}",
            href=f"/mailings/{letter['mailing_id']}/letters/{letter_id}",
        )


def add_note(letter_id: int, detail: str, user_name: str = ""):
    letter = get_letter(letter_id)
    note = (detail or "").strip()
    with db.connect() as conn:
        _add_event(conn, letter_id, "note", note, user_name)
    if letter and note:
        db.log_activity(
            by_user=user_name,
            kind="letter_note",
            detail=f"«{letter.get('org_name') or letter_id}»: {note}",
            href=f"/mailings/{letter['mailing_id']}/letters/{letter_id}",
        )


def zip_letters(mailing_id: int) -> Path | None:
    letters = [row for row in letters_for(mailing_id) if row.get("pdf_name")]
    if not letters:
        return None
    folder = _dir(mailing_id)
    zip_path = folder / "letters.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for row in letters:
            pdf = letter_pdf_path(mailing_id, row["id"])
            if not pdf.exists():
                continue
            safe_name = f"{(row['org_name'] or 'org')[:80]}.pdf"
            safe_name = "".join(ch if ch.isalnum() or ch in " ._-" else "_" for ch in safe_name)
            zf.write(pdf, safe_name)
    return zip_path
