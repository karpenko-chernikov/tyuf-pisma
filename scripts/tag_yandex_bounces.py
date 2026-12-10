"""Пометить организации с bounce Gmail целью «отправить с Яндекса».

Идемпотентно: существующие цели не затирает. Сверка по email людей.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import db  # noqa: E402

TAG = "отправить с Яндекса"

# Адреса из Google Takeout: Delivery Status Notification (Failure).
FAILED_EMAILS = """
sozvezdie@tularegion.org
s3_kst@mail.52gov.ru
rocod@tau18.udmr.ru
olimptcenter@yandex.ru
sch45@aaanet.ru
akl@edu54.ru
ygl@yakadm.ru
l38_nn@mail.52gov.ru
gim25@mosk.stavregion.ru
lycey-odar45@mail.ru
licei_shm.nmsk@tularegion.org
s_5_kar@edu54.ru
l40_nn@mail.52gov.ru
vhg@vhg.ru
licey14@podved-mo.udmr.ru
l87_nn@mail.52gov.ru
licey.uzl@tularegion.org
ftl@yaguo.ru
s_93_bar@edu54.ru
lic14@mosk.stavregion.ru
lic.131@tatar.ru
g26.nc@tatar.ru
licey-83@mail.ru
school57@edu.tgl.ru
mur3@vsevobr.ru
licey41@podved-mo.udmr.ru
so_g1@63edu.ru
s_yag_kar@edu54.ru
licey.engineer@tatar.ru
l6_berdsk@edu54.ru
gimnaziya.uzl@tularegion.org
g7.kzn@tatar.ru
l28_nn@mail.52gov.ru
emli29@podved-mo.udmr.ru
l15_sar@mail.52gov.ru
s_10_kuyb@edu54.ru
licei.nmsk@tularegion.org
school17.uzl@tularegion.org
gimnaziya4@permedu.online
lyceum5@volgadmin.ru
school115@bou.omskportal.ru
shuhov-lycee@beluo31.ru
gymnasium7@volgadmin.ru
arcticum@yanao.ru
so_cod@63edu.ru
gymnasium1@volgadmin.ru
school9@beluo31.ru
shkola146@permedu.online
info@pers49.ru
polyaris01@adygheya.gov.ru
dep_obr@goradm.irkutsk.ru
014@crimeaedu.ru
cmayak@mail.ru
maniskatel@crimeaedu.ru
tula-l2@tularegion.org
school@sch2.ru
internat@internat.msu.ru
info@ftl.mipt.ru
info@kc-74.ru
lizunov-dp@kc-74.ru
cdod@mosk.stavregion.ru
main@samara.edu.ru
so_cod@samara.edu.ru
""".strip().splitlines()


def _emails_of(raw: str) -> list[str]:
    out = []
    for part in re.split(r"[;,\s]+", (raw or "").strip()):
        em = part.strip().casefold()
        if "@" in em:
            out.append(em)
    return out


def main() -> int:
    wanted = {line.strip().casefold() for line in FAILED_EMAILS if line.strip()}
    db.init()
    with db.connect() as conn:
        people = conn.execute(
            """
            SELECT p.org_id, p.email
            FROM people p
            JOIN orgs o ON o.id = p.org_id
            WHERE p.email != '' AND IFNULL(o.deleted_at, '') = ''
            """
        ).fetchall()

        org_ids: set[int] = set()
        matched_emails: set[str] = set()
        for row in people:
            for em in _emails_of(row["email"]):
                if em in wanted:
                    org_ids.add(int(row["org_id"]))
                    matched_emails.add(em)

        added = 0
        already = 0
        for org_id in sorted(org_ids):
            if db.add_org_tag(org_id, TAG, conn=conn):
                added += 1
            else:
                already += 1

        total = conn.execute(
            "SELECT COUNT(*) AS n FROM org_tags WHERE tag = ?", (TAG,)
        ).fetchone()["n"]

    unmatched = sorted(wanted - matched_emails)
    print(f"failed emails: {len(wanted)}")
    print(f"matched emails: {len(matched_emails)}")
    print(f"orgs: {len(org_ids)} (added={added}, already={already})")
    print(f"total with tag «{TAG}»: {total}")
    if unmatched:
        print("unmatched:")
        for em in unmatched:
            print(f"  {em}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
