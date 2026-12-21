"""Fetch Estonian e-Business Register open data and write a small extract.

Source   : https://avaandmed.ariregister.rik.ee/en/downloading-open-data
Publisher: Centre of Registers and Information Systems (RIK), Estonia
Licence  : Creative Commons Attribution 4.0 (CC BY 4.0), as linked from the
           download page.

The script downloads four published files (about 270 MB zipped), keeps a
deterministic sample of companies and writes CSV files to data/raw/.
Only the standard library is used.

What is copied verbatim and what is derived
-------------------------------------------
annual_reports, report_revenue_by_activity, report_revenue_by_country and
emtak_activities are filtered copies of the published records.

company_states is derived. The register publishes the *current* state of each
company only, so there is no file to snapshot for past dates. To exercise a
Type 2 dimension with real changes, this script rebuilds the state of each
sampled company as of every 31 December from 2019 to 2025, plus the download
date, from records that carry real dates:

* status         : the dated status history (yldandmed.staatused)
* municipality,
  county         : the address stated in the latest annual report whose fiscal
                   period ended on or before the as-of date and that states an
                   address; on the download date, the current registered
                   address for companies no report has stated an address for
* size_category  : "minimaalne kategooria andmete alusel" of the latest such
                   report that states a category
* name,
  legal form     : current values only. Past names are not published, so a
                   rename before the download date is not visible.

Personal data: sole proprietors are excluded, only five commercial legal forms
are kept, and street addresses, contact details, officers and shareholders are
not extracted.
"""

from __future__ import annotations

import argparse
import codecs
import csv
import datetime as dt
import io
import json
import re
import sys
import urllib.request
import zipfile
from collections.abc import Iterator
from pathlib import Path

BASE_URL = "https://avaandmed.ariregister.rik.ee/sites/default/files"
SOURCE_PAGE = "https://avaandmed.ariregister.rik.ee/en/downloading-open-data"
LICENCE = "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/legalcode)"

# The annual report files carry a "data up to" date in their name. Update the
# three names below when the publisher issues a new cut.
FILES = {
    "general_data": "avaandmed/ettevotja_rekvisiidid__yldandmed.json.zip",
    "annual_reports": "1.aruannete_yldandmed_kuni_30112026_0.zip",
    "revenue_by_activity": "2.EMTAK_myygitulu_kuni_30112026_0.zip",
    "revenue_by_country": "3.myygitulu_geograafiline_kuni_30112026_0.zip",
}

# OÜ private limited company, AS public limited company, TÜ general
# partnership, UÜ limited partnership, TÜH commercial association.
COMMERCIAL_LEGAL_FORMS = {"OÜ", "AS", "TÜ", "UÜ", "TÜH"}
YEAR_END_DATES = [dt.date(year, 12, 31) for year in range(2019, 2026)]

# Published header -> column name written to data/raw/annual_reports.csv.
ANNUAL_REPORT_COLUMNS = {
    "report_id": "report_id",
    "registrikood": "registrikood",
    "õiguslik vorm": "oiguslik_vorm",
    "aruandeaasta": "aruandeaasta",
    "kas konsolideeritud?": "kas_konsolideeritud",
    "period_start": "period_start",
    "period_end": "period_end",
    "esitatud_kpv": "esitatud_kpv",
    "kas auditeeritud?": "kas_auditeeritud",
    "valitud aruanne kategooria": "valitud_aruanne_kategooria",
    "minimaalne kategooria andmete alusel": "minimaalne_kategooria_andmete_alusel",
}

USER_AGENT = "dbt-reference-warehouse-fetch/1.0"


def download(name: str, cache_dir: Path) -> tuple[Path, str]:
    """Download one published file unless it is already cached."""
    url = f"{BASE_URL}/{FILES[name]}"
    target = cache_dir / Path(FILES[name]).name
    if not target.exists():
        print(f"downloading {url}")
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=600) as response:
            tmp = target.with_suffix(".part")
            with tmp.open("wb") as handle:
                while chunk := response.read(1 << 20):
                    handle.write(chunk)
            tmp.replace(target)
    else:
        print(f"using cached {target.name}")
    return target, url


def iter_json_array(path: Path) -> Iterator[dict]:
    """Stream the objects of a zipped top-level JSON array."""
    decoder = json.JSONDecoder()
    with zipfile.ZipFile(path) as archive:
        with archive.open(archive.infolist()[0]) as raw:
            reader = codecs.getreader("utf-8")(raw)
            buffer, pos = "", 0
            while True:
                data = reader.read(1 << 22)
                buffer, pos = buffer[pos:] + data, 0
                while True:
                    while pos < len(buffer) and buffer[pos] in " \r\n\t,[":
                        pos += 1
                    if pos >= len(buffer) or buffer[pos] == "]":
                        break
                    try:
                        item, pos = decoder.raw_decode(buffer, pos)
                    except json.JSONDecodeError:
                        break  # object continues in the next chunk
                    yield item
                if not data:
                    return


def iter_csv(path: Path) -> Iterator[dict]:
    """Stream the rows of a zipped, semicolon-separated UTF-8 CSV file."""
    with zipfile.ZipFile(path) as archive:
        with archive.open(archive.infolist()[0]) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")
            yield from csv.DictReader(text, delimiter=";")


def parse_date(value: str | None) -> dt.date | None:
    """Parse the register's dd.mm.yyyy dates."""
    if not value:
        return None
    return dt.datetime.strptime(value, "%d.%m.%Y").date()


def split_location(address: str | None) -> tuple[str, str]:
    """Return (municipality, county) from an Estonian address string.

    The county is the part ending in "maakond"; the municipality is the part
    directly before it. Street and settlement parts are discarded.
    """
    if not address:
        return "", ""
    parts = [part.strip() for part in address.split(",")]
    for index, part in enumerate(parts):
        if part.endswith("maakond"):
            return (parts[index - 1] if index > 0 else ""), part
    return "", ""


def status_as_of(history: list[dict], as_of: dt.date) -> tuple[str, str]:
    """Return (code, text) of the status in force on the as-of date.

    A company without a status history has no status: ("", ""). When every
    entry starts after the as-of date, the earliest one is returned, because
    the register dates some first entries later than the registration.
    """
    if not history:
        return "", ""
    dated = sorted(
        ((parse_date(entry.get("algus_kpv")) or dt.date.min, entry) for entry in history),
        key=lambda pair: pair[0],
    )
    current = dated[0][1]
    for start, entry in dated:
        if start <= as_of:
            current = entry
    return current.get("staatus") or "", current.get("staatus_tekstina") or ""


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--cache-dir", type=Path, default=Path(".cache/downloads"))
    parser.add_argument("--out-dir", type=Path, default=Path("data/raw"))
    parser.add_argument(
        "--modulus",
        type=int,
        default=120,
        help="keep companies whose registry code modulo this value equals --remainder",
    )
    parser.add_argument("--remainder", type=int, default=7)
    args = parser.parse_args()
    args.cache_dir.mkdir(parents=True, exist_ok=True)

    paths, urls = {}, {}
    for name in FILES:
        paths[name], urls[name] = download(name, args.cache_dir)
    download_date = dt.date.fromtimestamp(paths["general_data"].stat().st_mtime)
    as_of_dates = [*YEAR_END_DATES, download_date]

    # Pass 1: general data. Keep sampled companies and the activity code list.
    companies: dict[str, dict] = {}
    activities: dict[tuple[str, str], str] = {}
    for item in iter_json_array(paths["general_data"]):
        general = item["yldandmed"]
        declared = [
            (a.get("emtak_versioon_tekstina"), a.get("emtak_kood"), a.get("emtak_tekstina"))
            for a in general.get("teatatud_tegevusalad") or []
        ]
        reported = [
            (
                a.get("tegevusala_emtak_versioon"),
                a.get("tegevusala_emtak_kood"),
                a.get("tegevusala_emtak_tekstina"),
            )
            for a in general.get("info_majandusaasta_aruannetest") or []
        ]
        for version, code, text in declared + reported:
            if version and code and text:
                activities[(version, code)] = text
        code = int(item["ariregistri_kood"])
        if code % args.modulus != args.remainder:
            continue
        if general.get("oiguslik_vorm") not in COMMERCIAL_LEGAL_FORMS:
            continue
        companies[str(code)] = item
    print(f"sampled companies: {len(companies)}")

    # Pass 2: annual reports of the sampled companies.
    reports = [
        {target: row[source] for source, target in ANNUAL_REPORT_COLUMNS.items()}
        for row in iter_csv(paths["annual_reports"])
        if row["registrikood"] in companies
    ]
    report_ids = {row["report_id"] for row in reports}

    activity_rows = [
        {
            "report_id": row["report_id"],
            "emtak": row["emtak"],
            "jaotatud_myygitulu": row["Jaotatud müügitulu"],
            "pohitegevusala": row["põhitegevusala"],
            "emtak_version": row["emtak_version"],
        }
        for row in iter_csv(paths["revenue_by_activity"])
        if row["report_id"] in report_ids
    ]
    country_rows = [
        {
            "report_id": row["report_id"],
            "riigi_nimetus": row["Riigi nimetus"],
            "myygitulu": row["Müügitulu geograafiliste piirkondade lõikes"],
        }
        for row in iter_csv(paths["revenue_by_country"])
        if row["report_id"] in report_ids
    ]

    # Size category per company and fiscal period end. Where a company filed
    # both a consolidated and an unconsolidated report, use the unconsolidated.
    size_by_period: dict[tuple[str, dt.date], str] = {}
    for row in sorted(reports, key=lambda r: r["kas_konsolideeritud"], reverse=True):
        period_end = parse_date(row["period_end"])
        if period_end:
            key = (row["registrikood"], period_end)
            size_by_period[key] = row["minimaalne_kategooria_andmete_alusel"]

    # Rebuild one state row per company per as-of date.
    states: dict[dt.date, list[dict]] = {as_of: [] for as_of in as_of_dates}
    for code, item in sorted(companies.items(), key=lambda kv: int(kv[0])):
        general = item["yldandmed"]
        registered = parse_date(general.get("esmaregistreerimise_kpv"))
        report_info = sorted(
            (
                (parse_date(info.get("majandusaasta_perioodi_lopp_kpv")), info)
                for info in general.get("info_majandusaasta_aruannetest") or []
                if info.get("majandusaasta_perioodi_lopp_kpv")
            ),
            key=lambda pair: pair[0],
        )
        current_address = (general.get("aadressid") or [{}])[0]
        for as_of in as_of_dates:
            if registered and registered > as_of:
                continue
            municipality = county = size_category = ""
            for period_end, info in report_info:
                if period_end > as_of:
                    continue
                # Keep the last known value when a report omits one.
                location = split_location(info.get("ettevotja_aadress_aruandes"))
                if location[1]:
                    municipality, county = location
                size_category = size_by_period.get((code, period_end)) or size_category
            if as_of == download_date and not county:
                # Only when no annual report states an address. Taking the
                # register's address for every company on the last delivery
                # would show a change wherever the two sources differ.
                municipality, county = split_location(current_address.get("ehak_nimetus"))
            status_code, status_text = status_as_of(general.get("staatused") or [], as_of)
            states[as_of].append(
                {
                    "as_of_date": as_of.isoformat(),
                    "ariregistri_kood": code,
                    "nimi": item["nimi"],
                    "oiguslik_vorm": general.get("oiguslik_vorm") or "",
                    "oiguslik_vorm_tekstina": general.get("oiguslik_vorm_tekstina") or "",
                    "staatus": status_code,
                    "staatus_tekstina": status_text,
                    "esmaregistreerimise_kpv": general.get("esmaregistreerimise_kpv") or "",
                    "municipality": municipality,
                    "county": county,
                    "size_category": size_category,
                }
            )

    used_activities = {(row["emtak_version"], row["emtak"]) for row in activity_rows}
    activity_list = [
        {"emtak_version": version, "emtak": code, "emtak_tekstina": text}
        for (version, code), text in sorted(activities.items())
        if re.fullmatch(r"EMTAK 20(08|25)", version)
    ]
    missing = sorted(used_activities - set(activities))

    out = args.out_dir
    for stale in (out / "company_states").glob("company_states_*.csv"):
        stale.unlink()
    counts = {
        "annual_reports": write_csv(
            out / "annual_reports.csv", list(ANNUAL_REPORT_COLUMNS.values()), reports
        ),
        "report_revenue_by_activity": write_csv(
            out / "report_revenue_by_activity.csv",
            ["report_id", "emtak", "jaotatud_myygitulu", "pohitegevusala", "emtak_version"],
            activity_rows,
        ),
        "report_revenue_by_country": write_csv(
            out / "report_revenue_by_country.csv",
            ["report_id", "riigi_nimetus", "myygitulu"],
            country_rows,
        ),
        "emtak_activities": write_csv(
            out / "emtak_activities.csv",
            ["emtak_version", "emtak", "emtak_tekstina"],
            activity_list,
        ),
    }
    state_columns = list(next(iter(states[download_date]), {}).keys())
    for as_of, rows in states.items():
        counts[f"company_states_{as_of.isoformat()}"] = write_csv(
            out / "company_states" / f"company_states_{as_of.isoformat()}.csv",
            state_columns,
            rows,
        )

    manifest = {
        "source_page": SOURCE_PAGE,
        "licence": LICENCE,
        "download_date": download_date.isoformat(),
        "source_files": urls,
        "sample_rule": (
            f"registry code % {args.modulus} == {args.remainder}, "
            f"legal form in {sorted(COMMERCIAL_LEGAL_FORMS)}"
        ),
        "as_of_dates": [as_of.isoformat() for as_of in as_of_dates],
        "row_counts": counts,
        "activity_codes_without_name": [list(key) for key in missing],
    }
    (out / "extract_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(json.dumps(counts, indent=2))
    print(f"activity codes used in the extract without a name: {len(missing)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
