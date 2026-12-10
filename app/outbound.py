"""Почтовые ящики (SMTP) и отправка писем рассылки."""

from __future__ import annotations

import base64
import hashlib
import imaplib
import os
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

from app import db
from app import mailings

# Пауза между письмами — меньше шансов упереться в лимит SMTP/провайдера.
DEFAULT_SEND_PAUSE = 2.5
# Сколько писем за один HTTP-запрос (прокси обычно рвёт длинные запросы).
DEFAULT_BATCH_SIZE = 3

# Яндекс/провайдер режет массовую отправку — дальше крутить ту же пачку бессмысленно.
_SPAM_MARKERS = ("spam", "5.7.1", "blocked by spam", "spamsource")

DEFAULT_EMAIL_SUBJECT = "Приглашение на Открытый Всероссийский ТЮФ — {{school}}"

DEFAULT_EMAIL_BODY = """{{greeting}}

Направляем вам письмо-приглашение к участию в Открытом Всероссийском турнире юных физиков.
Документы — во вложении (PDF).

С уважением,
оргкомитет Открытого Всероссийского ТЮФ
rosypt.ru
"""

# host, port, security: starttls | ssl | none
SMTP_PRESETS = {
    "gmail.com": ("smtp.gmail.com", 587, "starttls"),
    "googlemail.com": ("smtp.gmail.com", 587, "starttls"),
    "yandex.ru": ("smtp.yandex.ru", 465, "ssl"),
    "yandex.com": ("smtp.yandex.com", 465, "ssl"),
    "ya.ru": ("smtp.yandex.ru", 465, "ssl"),
    "mail.ru": ("smtp.mail.ru", 465, "ssl"),
    "bk.ru": ("smtp.mail.ru", 465, "ssl"),
    "inbox.ru": ("smtp.mail.ru", 465, "ssl"),
    "list.ru": ("smtp.mail.ru", 465, "ssl"),
    "internet.ru": ("smtp.mail.ru", 465, "ssl"),
    "outlook.com": ("smtp.office365.com", 587, "starttls"),
    "hotmail.com": ("smtp.office365.com", 587, "starttls"),
    "live.com": ("smtp.office365.com", 587, "starttls"),
    "nsu.ru": ("smtp.nsu.ru", 587, "starttls"),
}

# IMAP для копии в «Отправленные» (SMTP сам туда обычно не кладёт).
IMAP_PRESETS = {
    "gmail.com": ("imap.gmail.com", 993),
    "googlemail.com": ("imap.gmail.com", 993),
    "yandex.ru": ("imap.yandex.ru", 993),
    "yandex.com": ("imap.yandex.com", 993),
    "ya.ru": ("imap.yandex.ru", 993),
    "mail.ru": ("imap.mail.ru", 993),
    "bk.ru": ("imap.mail.ru", 993),
    "inbox.ru": ("imap.mail.ru", 993),
    "list.ru": ("imap.mail.ru", 993),
    "internet.ru": ("imap.mail.ru", 993),
    "outlook.com": ("outlook.office365.com", 993),
    "hotmail.com": ("outlook.office365.com", 993),
    "live.com": ("outlook.office365.com", 993),
}


def init_tables(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS mail_accounts (
          id INTEGER PRIMARY KEY,
          label TEXT NOT NULL DEFAULT '',
          email TEXT NOT NULL,
          smtp_host TEXT NOT NULL DEFAULT '',
          smtp_port INTEGER NOT NULL DEFAULT 587,
          security TEXT NOT NULL DEFAULT 'starttls',
          username TEXT NOT NULL DEFAULT '',
          password_enc TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL DEFAULT ''
        );
        """
    )


def _secret_key() -> bytes:
    raw = os.environ.get("SECRET_KEY") or "tyuf-pisma-local"
    return hashlib.sha256(raw.encode("utf-8")).digest()


def encrypt_secret(plain: str) -> str:
    raw = (plain or "").encode("utf-8")
    key = _secret_key()
    out = bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))
    return "v1:" + base64.urlsafe_b64encode(out).decode("ascii")


def decrypt_secret(blob: str) -> str:
    text = blob or ""
    if not text.startswith("v1:"):
        return text
    try:
        raw = base64.urlsafe_b64decode(text[3:].encode("ascii"))
    except Exception:
        return ""
    key = _secret_key()
    out = bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))
    return out.decode("utf-8", errors="replace")


def suggest_smtp(email: str) -> dict:
    domain = (email or "").rsplit("@", 1)[-1].strip().casefold()
    host, port, security = SMTP_PRESETS.get(domain, ("", 587, "starttls"))
    return {"smtp_host": host, "smtp_port": port, "security": security, "domain": domain}


def apply_fields(text: str, data: dict | None) -> str:
    out = text or ""
    if not data:
        return out
    for key, value in data.items():
        val = "" if value is None else str(value)
        out = out.replace("{{" + key + "}}", val)
        out = out.replace("{{ " + key + " }}", val)
    # убрать незаполненные плейсхолдеры
    out = re.sub(r"\{\{\s*[a-zA-Z0-9_]+\s*\}\}", "", out)
    return out


def list_accounts() -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT id, label, email, smtp_host, smtp_port, security, username, created_at
            FROM mail_accounts
            ORDER BY id
            """
        ).fetchall()
    return [dict(row) for row in rows]


def get_account(account_id: int, *, with_password: bool = False) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM mail_accounts WHERE id = ?", (account_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    if with_password:
        item["password"] = decrypt_secret(item.pop("password_enc", ""))
    else:
        item.pop("password_enc", None)
    return item


def upsert_account(
    *,
    account_id: int | None = None,
    label: str,
    email: str,
    password: str = "",
    smtp_host: str = "",
    smtp_port: int = 587,
    security: str = "starttls",
    username: str = "",
) -> int:
    email = (email or "").strip()
    if not email or "@" not in email:
        raise ValueError("Укажите адрес почты")
    label = (label or "").strip() or email
    security = security if security in {"starttls", "ssl", "none"} else "starttls"
    try:
        smtp_port = int(smtp_port or 587)
    except (TypeError, ValueError):
        smtp_port = 587
    smtp_host = (smtp_host or "").strip()
    if not smtp_host:
        preset = suggest_smtp(email)
        smtp_host = preset["smtp_host"]
        smtp_port = preset["smtp_port"]
        security = preset["security"]
    if not smtp_host:
        raise ValueError("Укажите SMTP-сервер (для этого домена подсказка неизвестна)")
    username = (username or "").strip() or email
    with db.connect() as conn:
        if account_id:
            existing = conn.execute(
                "SELECT password_enc FROM mail_accounts WHERE id = ?", (account_id,)
            ).fetchone()
            if not existing:
                raise ValueError("Ящик не найден")
            enc = encrypt_secret(password) if password else existing["password_enc"]
            if password == "":
                enc = existing["password_enc"]
            conn.execute(
                """
                UPDATE mail_accounts
                SET label=?, email=?, smtp_host=?, smtp_port=?, security=?, username=?, password_enc=?
                WHERE id=?
                """,
                (label, email, smtp_host, smtp_port, security, username, enc, account_id),
            )
            return account_id
        if not password:
            raise ValueError("Укажите пароль или пароль приложения")
        cur = conn.execute(
            """
            INSERT INTO mail_accounts
              (label, email, smtp_host, smtp_port, security, username, password_enc, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                label,
                email,
                smtp_host,
                smtp_port,
                security,
                username,
                encrypt_secret(password),
                db._now(),
            ),
        )
        return cur.lastrowid


def delete_account(account_id: int) -> bool:
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM mail_accounts WHERE id = ?", (account_id,))
        return cur.rowcount > 0


def test_account(account_id: int) -> dict:
    account = get_account(account_id, with_password=True)
    if not account:
        return {"ok": False, "error": "Ящик не найден"}
    try:
        _smtp_login(account)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "error": ""}


def _smtp_connect(account: dict):
    """Открыть SMTP и залогиниться. Вызывающий закрывает через quit()."""
    host = account["smtp_host"]
    port = int(account["smtp_port"])
    user = account.get("username") or account["email"]
    password = account.get("password") or ""
    security = account.get("security") or "starttls"
    context = ssl.create_default_context()
    if security == "ssl":
        smtp = smtplib.SMTP_SSL(host, port, timeout=60, context=context)
    else:
        smtp = smtplib.SMTP(host, port, timeout=60)
        smtp.ehlo()
        if security == "starttls":
            smtp.starttls(context=context)
            smtp.ehlo()
    smtp.login(user, password)
    return smtp


def _smtp_close(smtp) -> None:
    if not smtp:
        return
    try:
        smtp.quit()
    except Exception:
        try:
            smtp.close()
        except Exception:
            pass


def _smtp_login(account: dict):
    smtp = _smtp_connect(account)
    _smtp_close(smtp)


def _is_spam_reject(err: str) -> bool:
    text = (err or "").casefold()
    if "554" not in text and "reject" not in text and "blocked" not in text:
        return "spam" in text
    return any(marker in text for marker in _SPAM_MARKERS)


def _build_message(
    *,
    account: dict,
    to_addr: str,
    subject: str,
    body: str,
    attachments: list[tuple[str, bytes]],
) -> EmailMessage:
    msg = EmailMessage()
    from_name = (account.get("label") or "").strip()
    from_email = account["email"]
    domain = from_email.rsplit("@", 1)[-1] if "@" in from_email else "localhost"
    msg["From"] = formataddr((from_name, from_email)) if from_name and from_name != from_email else from_email
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=domain)
    msg.set_content(body or "")
    for filename, data in attachments:
        msg.add_attachment(
            data,
            maintype="application",
            subtype="pdf",
            filename=filename,
        )
    return msg


def _send_via_smtp(account: dict, msg: EmailMessage, smtp=None) -> None:
    """Отправить сообщение. Если smtp передан — использовать его (не закрывать)."""
    if smtp is not None:
        smtp.send_message(msg)
        return
    conn = _smtp_connect(account)
    try:
        conn.send_message(msg)
    finally:
        _smtp_close(conn)


def _imap_endpoint(account: dict) -> tuple[str, int] | None:
    email = (account.get("email") or "").strip()
    domain = email.rsplit("@", 1)[-1].casefold() if "@" in email else ""
    if domain in IMAP_PRESETS:
        return IMAP_PRESETS[domain]
    smtp_host = (account.get("smtp_host") or "").strip().casefold()
    if smtp_host.startswith("smtp."):
        return ("imap." + smtp_host[5:], 993)
    return None


def _pick_sent_mailbox(imap: imaplib.IMAP4) -> str | None:
    """Найти папку «Отправленные» по флагу \\Sent или типичным именам."""
    typ, data = imap.list()
    if typ != "OK" or not data:
        return None
    flagged: str | None = None
    by_name: dict[str, str] = {}
    for raw in data:
        line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        # пример: (\HasNoChildren \Sent) "/" "Sent"
        if '"' in line:
            name = line.rsplit('"', 2)[-2]
        else:
            parts = line.split()
            name = parts[-1] if parts else ""
        if not name:
            continue
        by_name[name.casefold()] = name
        if "\\sent" in line.casefold():
            flagged = name
    if flagged:
        return flagged
    for cand in (
        "Sent",
        "Sent Items",
        "Sent Messages",
        "INBOX.Sent",
        "Отправленные",
        "&BB4EQgQ,BEAEMAQyBDs-",  # UTF-7 «Отправленные» у Яндекса иногда так
    ):
        hit = by_name.get(cand.casefold())
        if hit:
            return hit
    return None


def _save_to_sent(account: dict, msg: EmailMessage) -> str:
    """Положить копию в «Отправленные» по IMAP. Ошибки не роняют отправку."""
    endpoint = _imap_endpoint(account)
    if not endpoint:
        return "imap unknown"
    host, port = endpoint
    user = account.get("username") or account["email"]
    password = account.get("password") or ""
    if not password:
        return "no password"
    imap = None
    try:
        imap = imaplib.IMAP4_SSL(host, port, timeout=45)
        imap.login(user, password)
        mailbox = _pick_sent_mailbox(imap)
        if not mailbox:
            return "sent folder not found"
        typ, _ = imap.append(
            mailbox,
            "\\Seen",
            imaplib.Time2Internaldate(time.time()),
            msg.as_bytes(),
        )
        if typ != "OK":
            return f"append {typ}"
        return ""
    except Exception as exc:
        return str(exc)
    finally:
        if imap is not None:
            try:
                imap.logout()
            except Exception:
                try:
                    imap.shutdown()
                except Exception:
                    pass


def compose_for_letter(mailing: dict, letter: dict) -> dict:
    """Тема/текст с подстановкой и вложение для одного письма."""
    org = db.org_by_id(letter["org_id"])
    data = mailings.build_fields(mailing, org) if org else {
        "school": letter.get("org_name") or "",
        "greeting": "Уважаемые коллеги,",
        "email": letter.get("email") or "",
        "city": letter.get("city") or "",
        "director": letter.get("person_name") or "",
        "date": mailing.get("letter_date") or "",
    }
    subject = apply_fields(mailing.get("email_subject") or DEFAULT_EMAIL_SUBJECT, data)
    body = apply_fields(mailing.get("email_body") or DEFAULT_EMAIL_BODY, data)
    attach = int(mailing.get("email_attach") or 0) == 1
    pdf_path = None
    if attach and letter.get("pdf_name"):
        path = mailings.letter_pdf_path(mailing["id"], letter["id"])
        if path.exists():
            pdf_path = path
    return {
        "to": (letter.get("email") or "").strip(),
        "subject": subject.strip(),
        "body": body.strip(),
        "data": data,
        "pdf_path": pdf_path,
        "attach": attach,
    }


def send_letter(
    letter_id: int,
    user_name: str = "",
    *,
    account_id: int | None = None,
    account: dict | None = None,
    smtp=None,
) -> dict:
    letter = mailings.get_letter(letter_id)
    if not letter:
        return {"ok": False, "error": "Письмо не найдено", "reconnect": False}
    mailing = mailings.get_mailing(letter["mailing_id"])
    if not mailing:
        return {"ok": False, "error": "Рассылка не найдена", "reconnect": False}
    if account is None:
        aid = account_id or int(mailing.get("email_account_id") or 0)
        if not aid:
            return {
                "ok": False,
                "error": "Выберите ящик «От кого» в настройках отправки",
                "reconnect": False,
            }
        account = get_account(aid, with_password=True)
    if not account:
        return {"ok": False, "error": "Ящик не найден — добавьте в Кабинете", "reconnect": False}
    if not account.get("password"):
        return {"ok": False, "error": "У ящика нет пароля", "reconnect": False}
    draft = compose_for_letter(mailing, letter)
    to_addr = draft["to"]
    if not to_addr or "@" not in to_addr:
        return {"ok": False, "error": "У получателя нет почты", "reconnect": False}
    attachments: list[tuple[str, bytes]] = []
    if draft["attach"]:
        if not draft["pdf_path"]:
            return {"ok": False, "error": "Нет PDF — сначала соберите письма", "reconnect": False}
        path: Path = draft["pdf_path"]
        safe = "".join(
            ch if ch.isalnum() or ch in " ._-" else "_"
            for ch in f"{(letter.get('org_name') or 'letter')[:80]}.pdf"
        )
        attachments.append((safe, path.read_bytes()))
    try:
        msg = _build_message(
            account=account,
            to_addr=to_addr,
            subject=draft["subject"],
            body=draft["body"],
            attachments=attachments,
        )
        _send_via_smtp(account, msg, smtp=smtp)
    except Exception as exc:
        detail = f"Ошибка отправки: {exc}"
        with db.connect() as conn:
            conn.execute(
                "UPDATE mailing_letters SET status = 'failed', error = ? WHERE id = ?",
                (detail, letter_id),
            )
            mailings._add_event(conn, letter_id, "error", detail, user_name)
        db.log_activity(
            by_user=user_name,
            kind="letter_send_fail",
            detail=f"«{letter.get('org_name') or letter_id}»: {exc}",
            href=f"/mailings/{mailing['id']}/letters/{letter_id}",
            ref_id=letter_id,
        )
        return {"ok": False, "error": str(exc), "reconnect": True}

    sent_err = _save_to_sent(account, msg)
    note = f"Отправлено с {account['email']} → {to_addr}"
    if sent_err:
        note += f" (в «Отправленные» не удалось: {sent_err})"
    else:
        note += " · копия в «Отправленные»"
    mailings.mark_sent(letter_id, user_name, note)
    return {"ok": True, "error": "", "to": to_addr, "reconnect": False}


def _queue_for_mailing(
    mailing: dict,
    *,
    skip_sent: bool = True,
    skip_ids: set[int] | None = None,
) -> tuple[list[dict], dict]:
    """Очередь к отправке + счётчики пропусков.

    ready идут раньше failed: в одном прогоне сначала новые, без цикличного
    повтора только что упавших. skip_ids — уже тронутые в этой сессии UI.
    """
    skip_already = skip_no_mail = skip_no_pdf = skip_other = 0
    ready_rows: list[dict] = []
    failed_rows: list[dict] = []
    ignore = skip_ids or set()
    need_attach = int(mailing.get("email_attach") or 0) == 1
    for row in mailings.letters_for(mailing["id"]):
        if row.get("id") in ignore:
            continue
        status = row.get("status") or "new"
        if skip_sent and status in mailings.DONE_STATUSES:
            skip_already += 1
            continue
        if status == "error":
            skip_other += 1
            continue
        if status == "new" or (need_attach and not row.get("pdf_name")):
            skip_no_pdf += 1
            continue
        if not (row.get("email") or "").strip():
            skip_no_mail += 1
            continue
        if status not in mailings.SENDABLE_STATUSES and status not in {"ready", "failed"}:
            skip_other += 1
            continue
        if status == "failed":
            failed_rows.append(row)
        else:
            ready_rows.append(row)
    skips = {
        "skip_sent": skip_already,
        "skip_no_mail": skip_no_mail,
        "skip_no_pdf": skip_no_pdf,
        "skip_other": skip_other,
    }
    return ready_rows + failed_rows, skips


def mailing_status_counts(mailing_id: int) -> dict:
    counts = {"new": 0, "ready": 0, "failed": 0, "done": 0, "error": 0, "total": 0}
    for row in mailings.letters_for(mailing_id):
        status = row.get("status") or "new"
        counts["total"] += 1
        if status in mailings.DONE_STATUSES:
            counts["done"] += 1
        elif status in counts:
            counts[status] += 1
        else:
            counts["error"] += 1
    counts["sendable"] = counts["ready"] + counts["failed"]
    return counts


def send_mailing_batch(
    mailing_id: int,
    user_name: str = "",
    *,
    limit: int = DEFAULT_BATCH_SIZE,
    pause_sec: float = DEFAULT_SEND_PAUSE,
    skip_sent: bool = True,
    skip_ids: list[int] | set[int] | None = None,
) -> dict:
    """Отправить до limit писем за один заход. Повторный вызов продолжает очередь."""
    mailing = mailings.get_mailing(mailing_id)
    empty = {
        "ok": 0,
        "fail": 0,
        "processed": 0,
        "remaining": 0,
        "finished": True,
        "spam_stop": False,
        "attempted_ids": [],
        "skip_sent": 0,
        "skip_no_mail": 0,
        "skip_no_pdf": 0,
        "skip_other": 0,
        "error": "",
        "errors": [],
        "last_org": "",
        "status_counts": {},
    }
    if not mailing:
        return {**empty, "error": "Рассылка не найдена"}
    if not int(mailing.get("email_account_id") or 0):
        return {
            **empty,
            "error": "Сначала выберите ящик и сохраните настройки отправки",
            "finished": False,
        }
    try:
        limit = max(1, min(int(limit or DEFAULT_BATCH_SIZE), 20))
    except (TypeError, ValueError):
        limit = DEFAULT_BATCH_SIZE
    try:
        pause_sec = max(0.0, float(pause_sec if pause_sec is not None else DEFAULT_SEND_PAUSE))
    except (TypeError, ValueError):
        pause_sec = DEFAULT_SEND_PAUSE

    ignore: set[int] = set()
    for raw in skip_ids or []:
        try:
            ignore.add(int(raw))
        except (TypeError, ValueError):
            continue

    queue, skips = _queue_for_mailing(mailing, skip_sent=skip_sent, skip_ids=ignore)
    empty.update(skips)
    empty["status_counts"] = mailing_status_counts(mailing_id)
    if not queue:
        empty["finished"] = True
        empty["remaining"] = 0
        return empty

    account = get_account(int(mailing["email_account_id"]), with_password=True)
    if not account or not account.get("password"):
        return {**empty, "error": "Ящик не найден или нет пароля", "finished": False}

    batch = queue[:limit]
    ok = fail = 0
    errors: list[str] = []
    attempted_ids: list[int] = []
    last_org = ""
    spam_hit = False
    smtp = None
    try:
        smtp = _smtp_connect(account)
    except Exception as exc:
        return {
            **empty,
            "error": f"Не удалось войти в SMTP: {exc}",
            "finished": False,
            "remaining": len(queue),
        }

    try:
        for idx, row in enumerate(batch):
            if idx > 0 and pause_sec > 0:
                time.sleep(pause_sec)
            letter_id = int(row["id"])
            attempted_ids.append(letter_id)
            last_org = row.get("org_name") or ""
            result = send_letter(
                letter_id,
                user_name,
                account=account,
                smtp=smtp,
            )
            if result.get("ok"):
                ok += 1
                continue
            fail += 1
            err_text = str(result.get("error") or "")
            if len(errors) < 5:
                errors.append(f"{last_org}: {err_text}")
            if _is_spam_reject(err_text):
                spam_hit = True
                errors.append(
                    "Провайдер отклонил письмо как SPAM — останавливаем отправку, "
                    "чтобы не усугублять блокировку. Подождите и попробуйте позже "
                    "или смените ящик."
                )
                break
            if result.get("reconnect"):
                _smtp_close(smtp)
                smtp = None
                try:
                    time.sleep(min(3.0, pause_sec + 0.5))
                    smtp = _smtp_connect(account)
                except Exception as exc:
                    errors.append(f"Повторный вход в SMTP не удался: {exc}")
                    break
    finally:
        _smtp_close(smtp)

    # Не берём снова уже попробованные в этой сессии (в т.ч. свежие «не ушло»).
    next_ignore = ignore | set(attempted_ids)
    remaining_queue, _ = _queue_for_mailing(
        mailing, skip_sent=skip_sent, skip_ids=next_ignore
    )
    remaining = len(remaining_queue)
    finished = remaining == 0 or spam_hit
    counts = mailing_status_counts(mailing_id)
    if ok or fail:
        db.log_activity(
            by_user=user_name,
            kind="mailing_send",
            detail=(
                f"«{mailing.get('title') or mailing_id}» · пачка +{ok}/−{fail}, "
                f"осталось {remaining}"
                + (" · SPAM-стоп" if spam_hit else "")
            ),
            href=f"/mailings/{mailing_id}",
            ref_id=mailing_id,
        )
    return {
        "ok": ok,
        "fail": fail,
        "processed": ok + fail,
        "remaining": remaining,
        "finished": finished,
        "spam_stop": spam_hit,
        "attempted_ids": attempted_ids,
        "skip_sent": skips["skip_sent"],
        "skip_no_mail": skips["skip_no_mail"],
        "skip_no_pdf": skips["skip_no_pdf"],
        "skip_other": skips["skip_other"],
        "error": "; ".join(errors),
        "errors": errors,
        "last_org": last_org,
        "status_counts": counts,
    }


def send_mailing(
    mailing_id: int,
    user_name: str = "",
    *,
    skip_sent: bool = True,
) -> dict:
    """Совместимость: шлёт всё пачками с одним SMTP на пачку (не одним гигантским запросом снаружи)."""
    mailing = mailings.get_mailing(mailing_id)
    empty = {
        "ok": 0,
        "fail": 0,
        "skip_sent": 0,
        "skip_no_mail": 0,
        "skip_no_pdf": 0,
        "skip_other": 0,
        "error": "",
    }
    if not mailing:
        return {**empty, "error": "Рассылка не найдена"}
    if not int(mailing.get("email_account_id") or 0):
        return {**empty, "error": "Сначала выберите ящик и сохраните настройки отправки"}

    total_ok = total_fail = 0
    skips = None
    errors: list[str] = []
    seen_ids: list[int] = []
    # защита от бесконечного цикла
    for _ in range(500):
        batch = send_mailing_batch(
            mailing_id,
            user_name,
            limit=DEFAULT_BATCH_SIZE,
            pause_sec=DEFAULT_SEND_PAUSE,
            skip_sent=skip_sent,
            skip_ids=seen_ids,
        )
        if batch.get("error") and not batch.get("processed"):
            if skips is None:
                return {
                    **empty,
                    "error": batch["error"],
                    "skip_sent": batch.get("skip_sent", 0),
                    "skip_no_mail": batch.get("skip_no_mail", 0),
                    "skip_no_pdf": batch.get("skip_no_pdf", 0),
                    "skip_other": batch.get("skip_other", 0),
                }
            break
        total_ok += int(batch.get("ok") or 0)
        total_fail += int(batch.get("fail") or 0)
        seen_ids.extend(int(i) for i in (batch.get("attempted_ids") or []))
        skips = {
            "skip_sent": batch.get("skip_sent", 0),
            "skip_no_mail": batch.get("skip_no_mail", 0),
            "skip_no_pdf": batch.get("skip_no_pdf", 0),
            "skip_other": batch.get("skip_other", 0),
        }
        if batch.get("error"):
            errors.append(batch["error"])
        if batch.get("finished") or batch.get("spam_stop"):
            break
        if not batch.get("processed"):
            break

    return {
        "ok": total_ok,
        "fail": total_fail,
        "skip_sent": (skips or {}).get("skip_sent", 0),
        "skip_no_mail": (skips or {}).get("skip_no_mail", 0),
        "skip_no_pdf": (skips or {}).get("skip_no_pdf", 0),
        "skip_other": (skips or {}).get("skip_other", 0),
        "error": "; ".join(errors[:3]),
    }
