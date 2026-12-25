import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BA_ENDPOINTS = [
    "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v4/jobs",
    "https://rest.arbeitsagentur.de/jobboerse/pc/v4/jobs",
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

HOME_OFFICE_RE = re.compile(
    r"\b(homeoffice|home-office|home office|remote|telearbeit|ortsunabh[aä]ngig|mobil(es)? arbeiten)\b",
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


def is_homeoffice(item: dict) -> bool:
    ort = item.get("arbeitsort") or {}
    text = " ".join(
        str(x)
        for x in [
            item.get("titel"),
            item.get("beruf"),
            ort.get("ort"),
            ort.get("region"),
            item.get("refnr"),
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
    last_error = RuntimeError(f"Keine Antwort für Query '{query}'")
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
            items = payload.get("stellenangebote")
            return items if isinstance(items, list) else []
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="ignore")[:200]
            last_error = RuntimeError(f"{endpoint} -> HTTP {exc.code}: {body}")
        except Exception as exc:
            last_error = exc
    raise last_error


def collect_bundesagentur_jobs() -> tuple[list[dict], int]:
    seen: dict[str, dict] = {}
    now_iso = datetime.now(timezone.utc).isoformat()
    successful_queries = 0

    for query in QUERIES:
        try:
            items = fetch_ba_page(query, page=1, size=100)
            successful_queries += 1
        except Exception as exc:
            print(f"[BA] Warnung bei Query '{query}': {exc}")
            continue

        for raw in items:
            ref = raw.get("refnr") or raw.get("hashId")
            if not ref:
                continue
            ext_id = str(ref)
            if ext_id in seen:
                continue

            homeoffice = is_homeoffice(raw)
            if not homeoffice:
                continue

            title = raw.get("titel") or raw.get("beruf") or "Ohne Titel"
            beruf = raw.get("beruf") or ""
            ort_obj = raw.get("arbeitsort") or {}
            ort = ort_obj.get("ort") or ort_obj.get("region") or "Unbekannt"
            score, ampel = score_job(title, beruf, homeoffice)

            seen[ext_id] = {
                "external_id": ext_id,
                "quelle": "Bundesagentur für Arbeit",
                "titel": title,
                "firma": raw.get("arbeitgeber") or "Unbekannt",
                "ort": ort,
                "url": raw.get("externeUrl")
                or f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{ext_id}",
                "kategorien": [beruf] if beruf else [],
                "homeoffice": homeoffice,
                "score": score,
                "ampel": ampel,
                "veroeffentlicht_am": raw.get("aktuelleVeroeffentlichungsdatum") or now_iso,
            }

    return list(seen.values()), successful_queries


def upsert_jobs_to_supabase(jobs: list[dict]) -> int:
    if not jobs:
        print("[BA] Keine Homeoffice-Treffer zum Speichern.")
        return 0

    supabase_url = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
    service_key = os.environ.get("SUPABASE_SERVICE_KEY") or ""
    if not supabase_url or not service_key:
        raise RuntimeError("SUPABASE_URL oder SUPABASE_SERVICE_KEY fehlt in der Umgebung.")

    url = f"{supabase_url}/rest/v1/jobs?on_conflict=quelle,external_id"
    body = json.dumps(jobs).encode("utf-8")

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
    with urllib.request.urlopen(req, timeout=30) as resp:
        _ = resp.read()

    print(f"[BA] {len(jobs)} Homeoffice-Jobs nach Supabase upsertet.")
    return len(jobs)


def main() -> None:
    jobs, successful_queries = collect_bundesagentur_jobs()
    if successful_queries == 0:
        print("[BA] Fehler: Alle Queries fehlgeschlagen (Endpunkt/Blockade prüfen).")
        sys.exit(1)
    if not jobs:
        print("[BA] Warnung: 0 Homeoffice-Jobs nach Filter.")
    upsert_jobs_to_supabase(jobs)


if __name__ == "__main__":
    main()
