import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BA_ENDPOINTS = [
    "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs",
    "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v4/app/jobs",
]
BA_API_KEY = "jobboerse-jobsuche"

QUERIES = [
    "Controller",
    "Controlling",
    "FP&A",
    "Interne Revision",
    "Bilanzbuchhalter",
    "Kaufmann",
]

STRICT_HOMEOFFICE_ONLY = os.environ.get("BA_STRICT_HOMEOFFICE", "0") == "1"

HOME_OFFICE_RE = re.compile(
    r"\b("
    r"homeoffice|home-office|home office|remote|telearbeit|"
    r"ortsunabh[aä]ngig|mobil(es)? arbeiten|hybrid|teilweise remote|"
    r"deutschlandweit|bundesweit"
    r")\b",
    re.IGNORECASE,
)

EXCLUDE_RE = re.compile(
    r"\b(einkauf|purchasing|procurement|vertrieb|sales|account manager|au[ßs]endienst|pflege|obst[eé]trique|dispositif m[eé]dical)\b",
    re.IGNORECASE,
)

TARGET_RE = re.compile(
    r"\b(controll|fp&a|revision|buchhalt|finanz|sap|power bi|kaufm)\b",
    re.IGNORECASE,
)


def extract_items(payload: dict) -> list[dict]:
    for key in ("ergebnisliste", "stellenangebote", "jobs"):
        val = payload.get(key)
        if isinstance(val, list):
            return val
    return []


def is_homeoffice(item: dict) -> bool:
    if bool(item.get("homeofficemoeglich")):
        return True

    lok = item.get("stellenlokationen")
    lok_text = ""
    if isinstance(lok, list) and lok:
        first = lok[0] if isinstance(lok[0], dict) else {}
        adr = first.get("adresse") if isinstance(first.get("adresse"), dict) else {}
        lok_text = " ".join(
            str(x) for x in [adr.get("ort"), adr.get("region"), adr.get("strasse")] if x
        )

    ort = item.get("arbeitsort") or {}
    text = " ".join(
        str(x)
        for x in [
            item.get("titel"),
            item.get("beruf"),
            item.get("stellenbeschreibung"),
            item.get("beschreibung"),
            lok_text,
            ort.get("ort"),
            ort.get("region"),
            item.get("refnr"),
            item.get("referenznummer"),
        ]
        if x
    )
    return bool(HOME_OFFICE_RE.search(text))


def score_job(title: str, beruf: str, homeoffice: bool) -> tuple[int, str]:
    text = f"{title} {beruf}".lower()
    if EXCLUDE_RE.search(text):
        return 0, "ROT"

    score = 40
    if TARGET_RE.search(text):
        score += 35
    if homeoffice:
        score += 15

    score = min(100, score)
    if score >= 70:
        ampel = "GRUEN"
    elif score >= 45:
        ampel = "GELB"
    else:
        ampel = "ROT"
    return score, ampel


def fetch_ba_page(query: str, page: int = 1, size: int = 100) -> list[dict]:
    params = urllib.parse.urlencode(
        {
            "was": query,
            "page": page,
            "size": size,
            "angebotsart": "1",
        }
    )
    errors: list[str] = []
    for endpoint in BA_ENDPOINTS:
        url = f"{endpoint}?{params}"
        req = urllib.request.Request(
            url,
            headers={
                "X-API-Key": BA_API_KEY,
                "User-Agent": "Mozilla/5.0",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            items = extract_items(payload)
            if items or endpoint == BA_ENDPOINTS[-1]:
                return items
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="ignore")[:160]
            errors.append(f"{endpoint} -> HTTP {exc.code}: {body}")
        except Exception as exc:
            errors.append(f"{endpoint} -> {exc}")

    raise RuntimeError(" | ".join(errors) if errors else f"Keine Antwort für '{query}'")


def collect_bundesagentur_jobs() -> tuple[list[dict], int, int]:
    seen: dict[str, dict] = {}
    now_iso = datetime.now(timezone.utc).isoformat()
    successful_queries = 0
    failed_queries = 0

    for query in QUERIES:
        try:
            items = fetch_ba_page(query, page=1, size=100)
            successful_queries += 1
        except Exception as exc:
            failed_queries += 1
            print(f"[BA] Warnung bei Query '{query}': {exc}")
            continue

        kept = 0
        for raw in items:
            ref = raw.get("referenznummer") or raw.get("refnr") or raw.get("hashId")
            if not ref:
                continue
            ext_id = str(ref)

            homeoffice = is_homeoffice(raw)
            if STRICT_HOMEOFFICE_ONLY and not homeoffice:
                continue

            title = raw.get("titel") or raw.get("beruf") or "Ohne Titel"
            beruf = raw.get("beruf") or ""
            firma = raw.get("arbeitgeber") or raw.get("firma") or "Unbekannt"

            lok = raw.get("stellenlokationen")
            ort = ""
            if isinstance(lok, list) and lok and isinstance(lok[0], dict):
                adr = lok[0].get("adresse") if isinstance(lok[0].get("adresse"), dict) else {}
                ort = adr.get("ort") or adr.get("region") or ""
            if not ort:
                ort_obj = raw.get("arbeitsort") or {}
                ort = ort_obj.get("ort") or ort_obj.get("region") or "Unbekannt"

            score, ampel = score_job(title, beruf, homeoffice)
            pub_date = (
                raw.get("aktuelleVeroeffentlichungsdatum")
                or raw.get("eintrittsdatum")
                or now_iso
            )

            if ext_id not in seen:
                seen[ext_id] = {
                    "external_id": ext_id,
                    "quelle": "Bundesagentur für Arbeit",
                    "titel": title,
                    "firma": firma,
                    "ort": ort,
                    "url": raw.get("externeUrl")
                    or f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{ext_id}",
                    "kategorien": [beruf] if beruf else [],
                    "homeoffice": homeoffice,
                    "score": score,
                    "ampel": ampel,
                    "veroeffentlicht_am": pub_date,
                }
                kept += 1

        print(f"[BA] Query '{query}': {len(items)} Rohjobs, {kept} neu.")

    return list(seen.values()), successful_queries, failed_queries


def upsert_jobs_to_supabase(jobs: list[dict]) -> int:
    if not jobs:
        print("[BA] Keine Treffer zum Speichern.")
        return 0

    supabase_url = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
    service_key = os.environ.get("SUPABASE_SERVICE_KEY") or ""
    if not supabase_url or not service_key:
        print("[BA] Hinweis: Supabase-Secrets fehlen, BA-Upsert übersprungen.")
        return 0

    prepared = []
    for j in jobs:
        row = dict(j)
        row.setdefault(
            "dedupe_key",
            f"{row.get('quelle', 'ba')}:{row.get('external_id', '')}",
        )
        prepared.append(row)

    url = f"{supabase_url}/rest/v1/jobs?on_conflict=quelle,external_id"
    inserted = 0
    batch_size = 50

    for i in range(0, len(prepared), batch_size):
        chunk = prepared[i : i + batch_size]
        body = json.dumps(chunk).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                "apikey": service_key,
                "Authorization": f"Bearer {service_key}",
                "Content-Type": "application/json",
                "Prefer": "resolution=merge-duplicates,return=minimal",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                _ = resp.read()
            inserted += len(chunk)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="ignore")[:400]
            print(
                f"[BA] Supabase HTTP {exc.code} bei Batch {i // batch_size + 1}: {err_body}"
            )
        except Exception as exc:
            print(f"[BA] Supabase Fehler bei Batch {i // batch_size + 1}: {exc}")

    print(f"[BA] {inserted}/{len(prepared)} Jobs nach Supabase upsertet.")
    return inserted


def main() -> None:
    try:
        jobs, ok_queries, fail_queries = collect_bundesagentur_jobs()
        if ok_queries == 0:
            print(
                f"[BA] Alle {fail_queries} Queries fehlgeschlagen – Dashboard bleibt unberührt (Exit 0)."
            )
            return
        upsert_jobs_to_supabase(jobs)
    except Exception as exc:
        print(f"[BA] Unerwarteter Fehler (nicht blockierend): {exc}")


if __name__ == "__main__":
    main()
