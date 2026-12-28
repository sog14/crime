#!/usr/bin/env python3
"""
Incremental FIR Crawler + GPS Geocoder for GitHub Pages (sog14/crime)
=====================================================================
Runs inside GitHub Actions (daily schedule OR triggered by the website button).
Reads existing data/firs.json, crawls https://scrb.bihar.gov.in/FIRiew.aspx,
adds ONLY brand-new FIRs, geocodes new addresses automatically (Google Maps
Geocoding API if GOOGLE_MAPS_API_KEY secret is set, else free OpenStreetMap
Nominatim), and writes:
  - data/firs.json          (used by your website dashboard & map)
  - data/firs.csv           (downloadable CSV)
  - data/meta.json          (last updated, counts, PS stats for website badges)
  - data/geocode_cache.json (persistent GPS cache so addresses aren't re-queried)
"""

import csv
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

# ---------------------------------------------------------------------------
# Configuration (overridden via GitHub Actions env vars)
# ---------------------------------------------------------------------------
SCRB_URL = "https://scrb.bihar.gov.in/FIRiew.aspx"
DISTRICT = os.getenv("FIR_DISTRICT", "Sitamarhi").strip()
MAX_GEOCODE = int(os.getenv("MAX_GEOCODE", "60"))
GOOGLE_MAPS_API_KEY = os.getenv("GOOGLE_MAPS_API_KEY", "").strip()

DATA_DIR = Path("data")
FIRS_JSON = DATA_DIR / "firs.json"
FIRS_CSV = DATA_DIR / "firs.csv"
META_JSON = DATA_DIR / "meta.json"
GEO_CACHE_JSON = DATA_DIR / "geocode_cache.json"

CRIME_HEADS: List[Tuple[str, re.Pattern]] = [
    ("Murder", re.compile(
        r"(?:\bB\.?N\.?S\.?\s*[-/]?\s*103(?:\(\d+\))?\b)|(?<!\d)103\(\d+\)(?!\d)|"
        r"(?:\bI\.?P\.?C\.?\s*[-/]?\s*302\b)|(?<!\d)302(?!\d)|\bmurder\b", re.I)),
    ("Loot", re.compile(
        r"(?:\bB\.?N\.?S\.?\s*[-/]?\s*309(?:\(\d+\))?\b)|(?<!\d)309\(\d+\)(?!\d)|"
        r"(?:\bI\.?P\.?C\.?\s*[-/]?\s*(?:392|394|397)\b)|(?<!\d)(?:392|394|397)(?!\d)|\bloot\b|\brobbery\b", re.I)),
    ("NDPS", re.compile(
        r"\bN\.?\s*D\.?\s*P\.?\s*S\.?\b|\bnarcotic\b|\bpsychotropic\b|"
        r"\b(?:8\(c\)|20\(b\)|21\([abc]\)|22\([abc]\)|27\(a\))\b", re.I)),
    ("Arms Act", re.compile(
        r"\barms\s*act\b|\b25\s*\(\s*1\s*[-–]?\s*[a-cB]\s*\)|\b(?:25|26|27|35)\s*(?:of\s*)?arms\b", re.I)),
    ("Organized Crime", re.compile(
        r"(?:\bB\.?N\.?S\.?\s*[-/]?\s*(?:111|112)(?:\(\d+\))?\b)|(?<!\d)(?:111|112)\(\d+\)(?!\d)|"
        r"\borgani[sz]ed\s+crime\b|\bcrime\s+syndicate\b", re.I)),
    ("House Dacoity", re.compile(
        r"(?:\bB\.?N\.?S\.?\s*[-/]?\s*310(?:\(\d+\))?\b)|(?<!\d)310\(\d+\)(?!\d)|"
        r"(?:\bI\.?P\.?C\.?\s*[-/]?\s*(?:395|396|398)\b)|(?<!\d)(?:395|396|398)(?!\d)|\bdacoity\b", re.I)),
    ("Ransom", re.compile(
        r"(?:\bB\.?N\.?S\.?\s*[-/]?\s*(?:140\(2\)|308(?:\(\d+\))?)\b)|"
        r"(?:\bI\.?P\.?C\.?\s*[-/]?\s*(?:364\s*A|384|386|387)\b)|\bransom\b|\bextortion\b|\brangdari\b", re.I)),
    ("Kidnapping", re.compile(
        r"(?:\bB\.?N\.?S\.?\s*[-/]?\s*(?:137|138|139|140|141|142)(?:\(\d+\))?\b)|"
        r"(?:\bI\.?P\.?C\.?\s*[-/]?\s*(?:363|364|364\s*A|365|366)\b)|\bkidnap(?:ping)?\b|\babduction\b", re.I)),
    ("Liquor", re.compile(
        r"\bexcise\b|\bprohibition\b|\bliquor\b|\balcohol\b|शराब|\bB\.?P\.?E\.?\s*act\b", re.I)),
]


# ---------------------------------------------------------------------------
# Parsing & Helpers
# ---------------------------------------------------------------------------
def parse_fir_date(fir_date: str, fir_no: str) -> Tuple[str, Optional[int], Optional[int]]:
    text = (fir_date or "").strip()
    for fmt in ("%d-%m-%Y %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(text.split(".")[0].strip(), fmt)
            return dt.strftime("%Y-%m-%d"), dt.year, dt.month
        except ValueError:
            pass
    m = re.search(r"(\d{1,2})[-/](\d{1,2})[-/](20\d{2})", text)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}", y, mo
    fno = (fir_no or "").strip()
    my = re.search(r"/\s*(20\d{2})\b", fno)
    if my:
        return "", int(my.group(1)), None
    my2 = re.search(r"/\s*(\d{2})\b", fno)
    if my2:
        yy = int(my2.group(1))
        return "", (2000 + yy if yy <= 35 else 1900 + yy), None
    return "", None, None


def classify_heads(sections: str) -> List[str]:
    txt = sections or ""
    return [name for name, pat in CRIME_HEADS if pat.search(txt)]


def make_key(rec: Dict) -> str:
    return "|".join([
        str(rec.get("district", "")).strip().lower(),
        str(rec.get("ps_dropdown", "")).strip().lower(),
        str(rec.get("fir_no", "")).strip().lower(),
        str(rec.get("fir_date", "")).strip().lower(),
    ])


def clean_address_query(address: str, ps_name: str, district: str) -> str:
    addr = re.sub(r"\s+", " ", (address or "").strip())
    addr = re.sub(r"\b(P\.?S\.?|Thana|Distt?\.?|Bihar|PIN\s*[-:]?\s*\d{6})\b", "", addr, flags=re.I)
    addr = re.sub(r"\s*\.\s*", " ", addr)
    addr = re.sub(r"[,;]+", ", ", addr).strip(" ,.")
    ps_clean = re.sub(r"\bPS\b", "", ps_name or "", flags=re.I).strip()
    return ", ".join(p for p in [addr[:85], ps_clean, district, "Bihar", "India"] if p)


def geocode(query: str, cache: Dict[str, Dict]) -> Tuple[Optional[float], Optional[float]]:
    k = query.strip().lower()
    if k in cache:
        return cache[k].get("lat"), cache[k].get("lon")

    if GOOGLE_MAPS_API_KEY:
        try:
            r = requests.get(
                "https://maps.googleapis.com/maps/api/geocode/json",
                params={"address": query, "key": GOOGLE_MAPS_API_KEY, "region": "in"},
                timeout=10,
            ).json()
            if r.get("status") == "OK" and r.get("results"):
                loc = r["results"][0]["geometry"]["location"]
                cache[k] = {"lat": loc["lat"], "lon": loc["lng"], "provider": "google_maps"}
                return loc["lat"], loc["lng"]
        except Exception:
            pass

    try:
        time.sleep(1.05)  # Polite Nominatim rate limit
        r = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": query, "format": "json", "limit": 1, "countrycodes": "in"},
            headers={"User-Agent": "sog14-crime-dashboard-bot/1.0 (https://github.com/sog14/crime)"},
            timeout=10,
        ).json()
        if isinstance(r, list) and r:
            lat, lon = float(r[0]["lat"]), float(r[0]["lon"])
            cache[k] = {"lat": lat, "lon": lon, "provider": "nominatim"}
            return lat, lon
    except Exception:
        pass

    cache[k] = {"lat": None, "lon": None, "provider": "none"}
    return None, None


# ---------------------------------------------------------------------------
# Selenium Crawler
# ---------------------------------------------------------------------------
def build_driver() -> webdriver.Chrome:
    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--window-size=1440,900")
    opts.add_argument(
        "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
    drv = webdriver.Chrome(options=opts)
    drv.set_page_load_timeout(120)
    return drv


def find_select_by_option(drv, text: str):
    target = text.strip().lower()
    for el in drv.find_elements(By.TAG_NAME, "select"):
        try:
            for opt in Select(el).options:
                if opt.text.strip().lower() == target:
                    return el
        except StaleElementReferenceException:
            continue
    return None


def find_ps_select(drv, dist_el):
    for el in drv.find_elements(By.TAG_NAME, "select"):
        if el != dist_el:
            meta = ((el.get_attribute("id") or "") + " " + (el.get_attribute("name") or "")).lower()
            if any(k in meta for k in ("ps", "station", "thana", "police")):
                return el
    for el in drv.find_elements(By.TAG_NAME, "select"):
        if el != dist_el:
            return el
    return None


def valid_options(select_el) -> List[Tuple[str, str]]:
    out = []
    for opt in Select(select_el).options:
        txt = opt.text.strip()
        val = (opt.get_attribute("value") or "").strip()
        if not txt or txt.startswith("--") or txt.lower() in {"select", "all", "select police station"}:
            continue
        if val in {"", "0", "-1"}:
            continue
        out.append((val, txt))
    return out


def find_search_btn(drv):
    btns = drv.find_elements(
        By.XPATH,
        "//input[(@type='submit' or @type='button') and contains(translate(@value,'SEARCH','search'),'search')] | "
        "//button[contains(translate(normalize-space(.),'SEARCH','search'),'search')]",
    )
    for b in btns:
        if b.is_displayed():
            return b
    raise RuntimeError("Search button not found.")


def select_district(drv, district: str):
    dist_el = find_select_by_option(drv, district)
    if dist_el is None:
        raise RuntimeError(f"District '{district}' not found.")
    old_ps = find_ps_select(drv, dist_el)
    Select(dist_el).select_by_visible_text(district)
    if old_ps is not None:
        try:
            WebDriverWait(drv, 15).until(EC.staleness_of(old_ps))
        except TimeoutException:
            time.sleep(2.5)
    WebDriverWait(drv, 30).until(lambda d: (
        (dd := find_select_by_option(d, district)) is not None
        and (pp := find_ps_select(d, dd)) is not None
        and len(valid_options(pp)) > 0
    ))
    time.sleep(0.8)


def parse_table(html: str, district: str, ps_label: str) -> List[Dict]:
    soup = BeautifulSoup(html, "lxml")
    table = soup.find("table", {"id": "example"})
    if table is None:
        return []
    out = []
    for tr in (table.find("tbody") or table).find_all("tr"):
        cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        if len(cells) < 8:
            continue
        while len(cells) < 11:
            cells.append("")
        iso_date, yr, mo = parse_fir_date(cells[2], cells[1])
        out.append({
            "fir_no": cells[1],
            "fir_date": cells[2],
            "fir_date_iso": iso_date,
            "year": yr,
            "month": mo,
            "complainant": cells[3],
            "address": cells[4],
            "accused": cells[5],
            "police_station": cells[6] or ps_label,
            "ps_dropdown": ps_label,
            "sections": cells[7],
            "crime_heads": classify_heads(cells[7]),
            "district": cells[8] or district,
            "incident_date": cells[9],
            "status": cells[10],
            "lat": None,
            "lon": None,
        })
    return out


# ---------------------------------------------------------------------------
# Main Pipeline
# ---------------------------------------------------------------------------
def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    existing: List[Dict] = []
    if FIRS_JSON.exists():
        try:
            existing = json.loads(FIRS_JSON.read_text(encoding="utf-8"))
        except Exception:
            existing = []
    existing_keys = {make_key(r) for r in existing}
    print(f"[INFO] Loaded {len(existing)} existing FIRs from {FIRS_JSON}")

    geo_cache: Dict[str, Dict] = {}
    if GEO_CACHE_JSON.exists():
        try:
            geo_cache = json.loads(GEO_CACHE_JSON.read_text(encoding="utf-8"))
        except Exception:
            geo_cache = {}

    drv = build_driver()
    new_records: List[Dict] = []
    try:
        drv.get(SCRB_URL)
        WebDriverWait(drv, 30).until(EC.presence_of_element_located((By.TAG_NAME, "select")))
        select_district(drv, DISTRICT)
        d_el = find_select_by_option(drv, DISTRICT)
        stations = valid_options(find_ps_select(drv, d_el))
        print(f"[INFO] Found {len(stations)} police stations for {DISTRICT}")

        for idx, (val, label) in enumerate(stations, start=1):
            print(f"  ({idx}/{len(stations)}) Crawling {label}...")
            try:
                drv.get(SCRB_URL)
                WebDriverWait(drv, 30).until(EC.presence_of_element_located((By.TAG_NAME, "select")))
                select_district(drv, DISTRICT)
                dd = find_select_by_option(drv, DISTRICT)
                Select(find_ps_select(drv, dd)).select_by_value(val)
                time.sleep(0.5)
                find_search_btn(drv).click()
                WebDriverWait(drv, 90).until(
                    lambda d: 'id="example"' in d.page_source or "no record" in d.page_source.lower()
                )
                time.sleep(1.0)
                parsed = parse_table(drv.page_source, DISTRICT, label)
                added_here = 0
                for rec in parsed:
                    k = make_key(rec)
                    if k not in existing_keys:
                        existing_keys.add(k)
                        new_records.append(rec)
                        added_here += 1
                print(f"      total={len(parsed)} | new={added_here}")
            except Exception as exc:
                print(f"      [WARN] Skipped {label}: {exc}")
            time.sleep(1.2)
    finally:
        drv.quit()

    # Combine existing + new ONLY (incremental!)
    all_records = existing + new_records

    # Automatic GPS Geocoding for records missing lat/lon (capped per run)
    geo_done = 0
    for rec in all_records:
        if rec.get("lat") is not None and rec.get("lon") is not None:
            continue
        q = clean_address_query(rec.get("address", ""), rec.get("ps_dropdown", ""), rec.get("district", ""))
        qk = q.lower()
        if qk in geo_cache:
            rec["lat"] = geo_cache[qk].get("lat")
            rec["lon"] = geo_cache[qk].get("lon")
            continue
        if geo_done >= MAX_GEOCODE:
            continue
        lat, lon = geocode(q, geo_cache)
        rec["lat"], rec["lon"] = lat, lon
        geo_done += 1

    # Save outputs
    FIRS_JSON.write_text(json.dumps(all_records, ensure_ascii=False, indent=None), encoding="utf-8")
    GEO_CACHE_JSON.write_text(json.dumps(geo_cache, ensure_ascii=False), encoding="utf-8")

    csv_cols = [
        "fir_no", "fir_date", "fir_date_iso", "year", "month", "district", "ps_dropdown",
        "complainant", "address", "accused", "sections", "crime_heads", "status", "lat", "lon",
    ]
    with FIRS_CSV.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=csv_cols)
        w.writeheader()
        for r in all_records:
            row = {c: r.get(c, "") for c in csv_cols}
            row["crime_heads"] = ", ".join(r.get("crime_heads", []))
            w.writerow(row)

    mapped_cnt = sum(1 for r in all_records if r.get("lat") is not None and r.get("lon") is not None)
    meta = {
        "district": DISTRICT,
        "last_updated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "total_firs": len(all_records),
        "new_added_last_run": len(new_records),
        "geocoded_firs": mapped_cnt,
        "new_geocoded_last_run": geo_done,
        "source": SCRB_URL,
    }
    META_JSON.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"[DONE] Total={len(all_records)} | New added={len(new_records)} | GPS mapped={mapped_cnt}")


if __name__ == "__main__":
    main()
