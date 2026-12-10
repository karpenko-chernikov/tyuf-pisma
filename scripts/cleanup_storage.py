#!/usr/bin/env python3
"""Освобождение места под PDF писем без потери статусов в БД.

По умолчанию dry-run. Удаляет файлы писем со статусом sent/replied
(шаблоны, annex и строки mailing_letters не трогает — PDF можно пересобрать).

Примеры:
  python scripts/cleanup_storage.py
  python scripts/cleanup_storage.py --apply
  python scripts/cleanup_storage.py --apply --zip
  python scripts/cleanup_storage.py --apply --keep-days 14
"""

from __future__ import annotations

import argparse
import sqlite3
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DB_PATH = DATA / "pisma.db"
MAILINGS = DATA / "mailings"

# статусы, для которых PDF уже не нужен для повторной отправки
ARCHIVABLE = ("sent", "replied")


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _parse_at(raw: str) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _letter_mtime_or_created(path: Path, created_at: str) -> datetime | None:
    if path.exists():
        return datetime.fromtimestamp(path.stat().st_mtime)
    return _parse_at(created_at)


def report() -> None:
    print(f"DB: {DB_PATH} exists={DB_PATH.exists()}")
    print(f"mailings dir: {MAILINGS} exists={MAILINGS.exists()}")
    if MAILINGS.exists():
        total = sum(p.stat().st_size for p in MAILINGS.rglob("*") if p.is_file())
        pdfs = list(MAILINGS.rglob("*.pdf"))
        print(f"mailings total: {total / 1024 / 1024:.1f} MB, pdf files: {len(pdfs)}")
    if not DB_PATH.exists():
        return
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT status, COUNT(*) AS n,
                   SUM(CASE WHEN IFNULL(pdf_name,'') <> '' THEN 1 ELSE 0 END) AS with_pdf
            FROM mailing_letters
            GROUP BY status
            ORDER BY n DESC
            """
        ).fetchall()
        print("letters by status:")
        for row in rows:
            print(f"  {row['status'] or '(empty)'}: {row['n']} (pdf_name set: {row['with_pdf']})")


def candidates(keep_days: int) -> list[dict]:
    if not DB_PATH.exists():
        return []
    cutoff = datetime.now() - timedelta(days=keep_days) if keep_days > 0 else None
    out: list[dict] = []
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT id, mailing_id, status, pdf_name, created_at, org_name
            FROM mailing_letters
            WHERE status IN ('sent', 'replied')
            ORDER BY mailing_id, id
            """
        ).fetchall()
    for row in rows:
        path = MAILINGS / str(row["mailing_id"]) / "letters" / f"{row['id']}.pdf"
        if not path.exists():
            continue
        when = _letter_mtime_or_created(path, row["created_at"] or "")
        if cutoff and when and when > cutoff:
            continue
        out.append(
            {
                "id": row["id"],
                "mailing_id": row["mailing_id"],
                "status": row["status"],
                "path": path,
                "size": path.stat().st_size,
                "org_name": row["org_name"] or "",
                "when": when,
            }
        )
    return out


def archive_zip(items: list[dict], apply: bool) -> Path | None:
    if not items:
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive_dir = DATA / "backups"
    archive_dir.mkdir(parents=True, exist_ok=True)
    zip_path = archive_dir / f"sent-letter-pdfs-{stamp}.zip"
    if not apply:
        print(f"would zip {len(items)} files → {zip_path}")
        return zip_path
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in items:
            arc = f"mailings/{item['mailing_id']}/letters/{item['id']}.pdf"
            zf.write(item["path"], arcname=arc)
    print(f"zipped → {zip_path} ({zip_path.stat().st_size / 1024 / 1024:.1f} MB)")
    return zip_path


def cleanup(keep_days: int, apply: bool, do_zip: bool) -> int:
    report()
    items = candidates(keep_days)
    total = sum(i["size"] for i in items)
    print(
        f"\ncandidates: {len(items)} PDF, {total / 1024 / 1024:.1f} MB "
        f"(status in {ARCHIVABLE}, keep_days={keep_days})"
    )
    for item in items[:15]:
        when = item["when"].isoformat(sep=" ", timespec="minutes") if item["when"] else "?"
        print(
            f"  m{item['mailing_id']}/l{item['id']} {item['size'] / 1024:.0f}KB "
            f"{item['status']} {when} {item['org_name'][:50]}"
        )
    if len(items) > 15:
        print(f"  … and {len(items) - 15} more")

    if not items:
        return 0

    if do_zip:
        archive_zip(items, apply=apply)

    freed = 0
    for item in items:
        if apply:
            item["path"].unlink(missing_ok=True)
        freed += item["size"]

    # pdf_name в БД оставляем — UI смотрит на наличие файла (has_pdf)
    mode = "deleted" if apply else "would delete"
    print(f"\n{mode}: {len(items)} files, {freed / 1024 / 1024:.1f} MB")
    if not apply:
        print("dry-run; pass --apply to remove files")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="реально удалить PDF")
    parser.add_argument(
        "--zip",
        action="store_true",
        help="перед удалением сложить PDF в data/backups/sent-letter-pdfs-*.zip",
    )
    parser.add_argument(
        "--keep-days",
        type=int,
        default=0,
        help="не трогать PDF новее N дней (0 = все sent/replied)",
    )
    parser.add_argument("--report-only", action="store_true", help="только сводка")
    args = parser.parse_args()
    if args.report_only:
        report()
        return 0
    return cleanup(keep_days=args.keep_days, apply=args.apply, do_zip=args.zip)


if __name__ == "__main__":
    raise SystemExit(main())
