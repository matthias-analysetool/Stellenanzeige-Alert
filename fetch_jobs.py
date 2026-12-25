import base64
import html
import os
import re
import time
from datetime import datetime, timezone
import requests
from bs4 import BeautifulSoup

SUPABASE_URL = os.environ["SUPABASE_URL"].strip().rstrip("/")
SUPABASE_KEY = os.environ["SUPABASE_SERVICE_KEY"].strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

BA_HEADERS = {
    "X-API-Key": "jobboerse-jobsuche",
    "User-Agent": "PersonalJobRadar/1.0",
}

# Suchbegriffe für die Bundesagentur (breit genug für flexible Dashboard-Filter)
BA_QUERIES = [
    "Projektcontroller",
    "Controller",
    "Supply Chain",
    "Einkauf",
    "Buchhaltung",
    "Logistik",
    "SAP MM",
    "Power BI",
    "Marketing",
]

# Schlüsselwörter für die zu-/abschaltbaren UI-Filter im Dashboard
CATEGORY_RULES = {
    "Controlling": [r"controll", r"forecast", r"budget", r"abweichungsanalyse"],
    "Buchhaltung": [r"buchhalt", r"bilanz", r"kreditoren", r"debitoren", r"accounting", r"datev"],
    "Einkauf": [r"einkauf", r"beschaffung", r"procurement", r"lieferant"],
    "Logistik": [r"logistik", r"supply chain", r"disposit", r"warenwirtschaft"],
    "SAP / Power BI": [r"sap", r"power bi", r"powerbi", r"erp", r"bi-tool"],
    "Marketing": [r"marketing", r"seo", r"performance", r"brand", r"content"],
}

BLACKLIST_TITLE = [
    "praktikum", "werkstudent", "ausbildung", "trainee", "minijob",
    "data engineer", "backend", "frontend", "devops", "call center",
]


def clean_html(raw: str) -> str:
    if not raw:
        return ""
    text = BeautifulSoup(html.unescape(raw), "html.parser").get_text(" ")
    return re.sub(r"\s+", " ", text).strip()


def make_dedupe_key(company: str, title: str) -> str:
    c = re.sub(r"\b(gmbh|ag|se|kg|mbh|ltd|inc|co)\b", "", (company or "").lower())
    t = re.sub(r"\(m/w/d\)|\(w/m/d\)|\(m/f/d\)", "", (title or "").lower())
    key = re.sub(r"[^a-z0-9]", "", f"{c}_{t}")
    return key[:180]


def detect_categories(title: str, desc: str) -> list[str]:
    blob = f"{title} {desc}".lower()
    cats = []
    for cat, patterns in CATEGORY_RULES.items():
        if any(re.search(p, blob) for p in patterns):
            cats.append(cat)
    return cats


def is_probably_german(text: str) -> bool:
    words = re.findall(r"[a-zäöüß]+", (text or "").lower())
    if len(words) < 20:
        return False
    de = sum(w in {"und", "der", "die", "das", "für", "mit", "bei", "deine", "aufgaben", "wir", "ein", "eine"} for w in words)
    en = sum(w in {"the", "and", "with", "you", "your", "for", "our", "responsibilities", "experience", "will"} for w in words)
    return de >= en


def extract_salary_from_text(text: str):
    matches = re.findall(r"(\d{2,3})[.\s]?000\s*(?:€|eur)?\s*[-–bis]+\s*(\d{2,3})[.\s]?000", (text or "").lower())
    if matches:
        a, b = int(matches[0][0]) * 1000, int(matches[0][1]) * 1000
        if 20000 <= a <= 250000 and 20000 <= b <= 250000:
            return min(a, b), max(a, b)
    return None, None


def compute_score(title: str, desc: str, cats: list[str], g_min):
    blob = f"{title} {desc}".lower()
    score = 0
    if any(c in cats for c in ("Controlling", "Einkauf", "Logistik", "Buchhaltung")):
        score += 30
    if "SAP / Power BI" in cats:
        score += 20
    if any(k in blob for k in ["workation", "eu-ausland", "ortsunabhängig", "remote eu", "ausland arbeiten"]):
        score += 25
    elif any(k in blob for k in ["100% remote", "100 % remote", "vollständig remote", "komplett im homeoffice"]):
        score += 10
    if any(k in blob for k in ["3 tage büro", "präsenzpflicht", "mindestens 2 tage", "mindestens 3 tage"]):
        score -= 30
    if any(k in blob for k in ["deutsch auf muttersprach", "arbeitssprache deutsch", "verhandlungssicheres deutsch"]):
        score += 15
    if any(k in blob for k in ["verhandlungssicheres englisch", "english c1", "c1/c2", "fluent english"]):
        score -= 20
    if any(k in blob for k in ["etl", "data warehouse", "snowflake", "databricks", "vba-programmierung"]):
        score -= 25
    if g_min is not None and g_min < 30000:
        score -= 35
    return max(0, min(100, score))


def fetch_ba_jobs():
    jobs = []
    seen_ref = set()
    for q in BA_QUERIES:
        params = {
            "was": q,
            "arbeitszeit": "ho",
            "angebotsart": 1,
            "zeitarbeit": "false",
            "pav": "false",
            "veroeffentlichtseit": 14,
            "page": 1,
            "size": 25,
        }
        try:
            r = requests.get(
                "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs",
                headers=BA_HEADERS,
                params=params,
                timeout=20,
            )
            if r.status_code != 200:
                r = requests.get(
                    "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v4/jobs",
                    headers=BA_HEADERS,
                    params=params,
                    timeout=20,
                )
            r.raise_for_status()
            items = r.json().get("stellenangebote", [])
        except Exception as e:
            print(f"BA Fehler bei '{q}': {e}")
            continue

        for item in items:
            refnr = item.get("refnr") or item.get("referenznummer")
            if not refnr or refnr in seen_ref:
                continue
            seen_ref.add(refnr)

            titel = item.get("titel", "")
            if any(b in titel.lower() for b in BLACKLIST_TITLE):
                continue

            firma = item.get("arbeitgeber", "")
            ort = (item.get("arbeitsort") or {}).get("ort", "") or "Remote / DE"
            desc = ""
            try:
                enc = base64.b64encode(refnr.encode()).decode()
                dr = requests.get(
                    f"https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v4/jobdetails/{enc}",
                    headers=BA_HEADERS,
                    timeout=15,
                )
                if dr.status_code == 200:
                    djson = dr.json()
                    desc = clean_html(djson.get("stellenangebotsBeschreibung", ""))
                time.sleep(0.25)
            except Exception:
                pass

            if desc and not is_probably_german(desc):
                continue

            cats = detect_categories(titel, desc)
            if not cats:
                continue

            g_min, g_max = extract_salary_from_text(desc)
            url = item.get("externeUrl") or f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}"
            jobs.append({
                "dedupe_key": make_dedupe_key(firma, titel),
                "quelle": "Bundesagentur",
                "externe_id": refnr,
                "titel": titel,
                "firma": firma,
                "ort": ort,
                "url": url,
                "beschreibung": desc[:4000],
                "kategorien": cats,
                "remote_flag": True,
                "gehalt_min": g_min,
                "gehalt_max": g_max,
                "score": compute_score(titel, desc, cats, g_min),
                "veroeffentlicht_am": item.get("aktuelleVeroeffentlichungsdatum"),
            })
        time.sleep(0.5)
    return jobs


def fetch_arbeitnow_jobs():
    jobs = []
    for page in (1, 2):
        try:
            r = requests.get(f"https://www.arbeitnow.com/api/job-board-api?page={page}", timeout=20)
            r.raise_for_status()
            payload = r.json()
        except Exception as e:
            print(f"Arbeitnow Fehler S.{page}: {e}")
            break

        for item in payload.get("data", []):
            if not item.get("remote"):
                continue
            titel = item.get("title", "")
            if any(b in titel.lower() for b in BLACKLIST_TITLE):
                continue
            desc = clean_html(item.get("description", ""))
            if not is_probably_german(f"{titel} {desc}"):
                continue
            cats = detect_categories(titel, desc)
            if not cats:
                continue

            firma = item.get("company_name", "")
            g_min, g_max = extract_salary_from_text(desc)
            ts = item.get("created_at")
            pub = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat() if ts else None

            jobs.append({
                "dedupe_key": make_dedupe_key(firma, titel),
                "quelle": "Arbeitnow",
                "externe_id": item.get("slug"),
                "titel": titel,
                "firma": firma,
                "ort": item.get("location") or "Remote EU/DE",
                "url": item.get("url", ""),
                "beschreibung": desc[:4000],
                "kategorien": cats,
                "remote_flag": True,
                "gehalt_min": g_min,
                "gehalt_max": g_max,
                "score": compute_score(titel, desc, cats, g_min),
                "veroeffentlicht_am": pub,
            })
        if not (payload.get("links") or {}).get("next"):
            break
        time.sleep(0.5)
    return jobs


def get_existing_keys() -> set[str]:
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
    }
    r = requests.get(f"{SUPABASE_URL}/rest/v1/jobs?select=dedupe_key", headers=headers, timeout=20)
    if r.status_code != 200:
        return set()
    return {row["dedupe_key"] for row in r.json()}


def upsert_jobs(rows: list[dict]):
    if not rows:
        return
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates",
    }
    existing = get_existing_keys()
    new_rows = [r for r in rows if r["dedupe_key"] not in existing]
    if not new_rows:
        print("Keine neuen Stellen gefunden.")
        return

    for i in range(0, len(new_rows), 50):
        chunk = new_rows[i:i+50]
        r = requests.post(
            f"{SUPABASE_URL}/rest/v1/jobs",
            headers=headers,
            json=chunk,
            timeout=25,
        )
        print(f"Batch {i//50+1}: HTTP {r.status_code} ({len(chunk)} neu)")


def main():
    all_jobs = []
    all_jobs.extend(fetch_ba_jobs())
    all_jobs.extend(fetch_arbeitnow_jobs())

    unique = {}
    for j in all_jobs:
        if j["dedupe_key"] not in unique or j["score"] > unique[j["dedupe_key"]]["score"]:
            unique[j["dedupe_key"]] = j

    rows = []
    for j in unique.values():
        if j["score"] >= 55:
            j["ampel"] = "GRUEN"
        elif j["score"] >= 30:
            j["ampel"] = "GELB"
        else:
            j["ampel"] = "ROT"
        rows.append(j)

    upsert_jobs(rows)


if __name__ == "__main__":
    main()
