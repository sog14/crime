#!/usr/bin/env python3
"""
Full-Coverage Incremental SCRB Bihar FIR Crawler + GPS Geocoder + Supabase Sync
===============================================================================
Tailored for sog14/crime (CrimeInsight React + Supabase app).

Key improvements:
- Fetches ALL police stations and ALL rows per station (expands DataTables length
  to "All" if paginated and retries transient failures up to 3 times).
- Uses a 4-part normalized dedup key matching the Supabase UNIQUE index:
    district_name | police_station | fir_no | fir_date
  (Previously omitted police_station, which dropped FIRs from other stations!)
- Inserts into Supabase station-by-station immediately after crawling so progress
  is never lost.
- Handles HTTP 409 unique violations safely: if a batch hits a duplicate, retries
  records individually so 1 duplicate never drops 199 valid new FIRs.
- Geocodes addresses -> latitude, longitude, place_of_occurrence_gr ("lat,lng")
  using GOOGLE_MAPS_API_KEY (if set) or free OpenStreetMap Nominatim (cached).
"""

import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import requests
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
SCRB_URL = "https://scrb.bihar.gov.in/FIRiew.aspx"
DISTRICT = os.getenv("FIR_DISTRICT", "Sitamarhi").strip()
MAX_GEOCODE = int(os.getenv("MAX_GEOCODE", "80"))
MAX_RETRIES_PER_PS = 3
GOOGLE_MAPS_API_KEY = os.getenv("GOOGLE_MAPS_API_KEY", "").strip()

# Supabase config (defaults match src/lib/supabase.ts fallback if secrets omitted)
SUPABASE_URL = (
    os.getenv("SUPABASE_URL")
    or os.getenv("VITE_SUPABASE_URL")
    or "https://evbikphmptlsdoobpvls.supabase.co"
).rstrip("/")
SUPABASE_KEY = (
    os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    or os.getenv("VITE_SUPABASE_ANON_KEY")
    or "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6ImV2YmlrcGhtcHRsc2Rvb2JwdmxzIiwicm9sZSI6ImFub24iLCJpYXQiOjE3NzIyMTMyNDYsImV4cCI6MjA4Nzc4OTI0Nn0.hUHDcH9THx2iHxGWnCUagdvozSAzZfjRu4SyNdIgeiQ"
)

DATA_DIR = Path("data")
PUBLIC_DATA_DIR = Path("public/data")
META_JSON = PUBLIC_DATA_DIR / "meta.json"
GEO_CACHE_JSON = DATA_DIR / "geocode_cache.json"
KNOWN_KEYS_JSON = DATA_DIR / "known_firs.json"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def parse_fir_date_iso(fir_date: str) -> str:
    """Convert SCRB date string (DD-MM-YYYY HH:MM:SS) to ISO YYYY-MM-DD HH:MM:SS."""
    text = (fir_date or "").strip()
    for fmt in (
        "%d-%m-%Y %H:%M:%S",
        "%d/%m/%Y %H:%M:%S",
        "%d-%m-%Y",
        "%d/%m/%Y",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(text.split(".")[0].strip(), fmt)
            return dt.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    return text


def make_key(district: str, ps: str, fir_no: str, fir_date: str) -> str:
    """4-part unique key matching Supabase unique index:
    LOWER(TRIM(district_name)) | LOWER(TRIM(police_station)) |
    REGEXP_REPLACE(LOWER(TRIM(fir_no)), r'\\s+', '') | TRIM(fir_date)
    """
    d_norm = str(district or "").strip().lower()
    ps_norm = str(ps or "").strip().lower()
    f_norm = re.sub(r"\s+", "", str(fir_no or "").strip().lower())
    dt_norm = parse_fir_date_iso(fir_date).strip()
    return f"{d_norm}|{ps_norm}|{f_norm}|{dt_norm}"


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
                cache[k] = {"lat": float(loc["lat"]), "lon": float(loc["lng"]), "provider": "google_maps"}
                return float(loc["lat"]), float(loc["lng"])
        except Exception:
            pass

    try:
        time.sleep(1.05)  # Polite Nominatim rate limit
        r = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": query, "format": "json", "limit": 1, "countrycodes": "in"},
            headers={"User-Agent": "sog14-crime-dashboard-bot/2.1 (https://github.com/sog14/crime)"},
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
# Supabase REST API Helpers
# ---------------------------------------------------------------------------
def sb_headers() -> Dict[str, str]:
    return {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
    }


def fetch_existing_supabase_keys() -> Set[str]:
    """Paginate through ALL rows in crime_records to build exact 4-part dedup set."""
    keys: Set[str] = set()
    page_size = 1000
    offset = 0
    while True:
        try:
            r = requests.get(
                f"{SUPABASE_URL}/rest/v1/crime_records",
                headers={**sb_headers(), "Range": f"{offset}-{offset + page_size - 1}"},
                params={
                    "select": "district_name,police_station,fir_no,fir_date",
                    "order": "created_at.asc",
                },
                timeout=30,
            )
            if r.status_code not in (200, 206):
                print(f"[WARN] Supabase key fetch returned {r.status_code}: {r.text[:200]}")
                break
            rows = r.json()
            if not rows:
                break
            for row in rows:
                keys.add(
                    make_key(
                        row.get("district_name", ""),
                        row.get("police_station", ""),
                        row.get("fir_no", ""),
                        row.get("fir_date", ""),
                    )
                )
            if len(rows) < page_size:
                break
            offset += page_size
        except Exception as exc:
            print(f"[WARN] Could not fetch existing keys from Supabase: {exc}")
            break
    return keys


def insert_supabase_batch(records: List[Dict]) -> Tuple[int, int]:
    """Insert records into Supabase. Returns (inserted_count, skipped_duplicates).
    If a batch hits HTTP 409 (unique violation), falls back to inserting row-by-row
    so one duplicate never causes valid new FIRs in the same batch to be dropped.
    """
    if not records:
        return 0, 0
    inserted = 0
    skipped = 0
    batch_size = 200
    url = f"{SUPABASE_URL}/rest/v1/crime_records"
    for i in range(0, len(records), batch_size):
        chunk = records[i : i + batch_size]
        try:
            r = requests.post(
                url,
                headers={**sb_headers(), "Prefer": "return=minimal,resolution=ignore-duplicates"},
                data=json.dumps(chunk),
                timeout=30,
            )
            if r.status_code in (200, 201, 204):
                inserted += len(chunk)
                continue
            if r.status_code == 409 or "23505" in (r.text or "") or "duplicate" in (r.text or "").lower():
                # Fallback: insert individually so non-duplicate rows are still saved
                for rec in chunk:
                    try:
                        r1 = requests.post(
                            url,
                            headers={**sb_headers(), "Prefer": "return=minimal"},
                            data=json.dumps(rec),
                            timeout=20,
                        )
                        if r1.status_code in (200, 201, 204):
                            inserted += 1
                        elif r1.status_code == 409 or "23505" in (r1.text or ""):
                            skipped += 1
                        else:
                            print(f"[WARN] Row insert failed ({r1.status_code}): {r1.text[:160]}")
                    except Exception as exc1:
                        print(f"[WARN] Row insert exception: {exc1}")
            else:
                print(f"[WARN] Supabase batch insert failed ({r.status_code}): {r.text[:250]}")
        except Exception as exc:
            print(f"[WARN] Supabase insert exception: {exc}")
    return inserted, skipped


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


def norm_text(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").strip().lower())


def find_select_by_option(drv, text: str):
    target = norm_text(text)
    for el in drv.find_elements(By.TAG_NAME, "select"):
        try:
            for opt in Select(el).options:
                if norm_text(opt.text) == target:
                    return el, opt.text.strip()
        except StaleElementReferenceException:
            continue
    return None, ""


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


def select_district(drv, district: str) -> str:
    dist_el, matched_label = find_select_by_option(drv, district)
    if dist_el is None:
        raise RuntimeError(f"District '{district}' not found.")
    old_ps = find_ps_select(drv, dist_el)
    Select(dist_el).select_by_visible_text(matched_label)
    if old_ps is not None:
        try:
            WebDriverWait(drv, 15).until(EC.staleness_of(old_ps))
        except TimeoutException:
            time.sleep(2.5)
    WebDriverWait(drv, 30).until(
        lambda d: (
            (res := find_select_by_option(d, district))[0] is not None
            and (pp := find_ps_select(d, res[0])) is not None
            and len(valid_options(pp)) > 0
        )
    )
    time.sleep(0.8)
    return matched_label


def expand_datatables_if_paginated(drv):
    """If SCRB wraps table#example with DataTables pagination, switch length to All (-1)."""
    try:
        drv.execute_script(
            """
            if (window.jQuery && jQuery.fn.DataTable && jQuery.fn.DataTable.isDataTable('#example')) {
                var dt = jQuery('#example').DataTable();
                dt.page.len(-1).draw(false);
            }
            """
        )
        time.sleep(0.6)
    except Exception:
        pass
    try:
        len_sel = drv.find_elements(By.NAME, "example_length")
        if len_sel:
            sel = Select(len_sel[0])
            for opt in sel.options:
                if opt.get_attribute("value") == "-1" or "all" in opt.text.lower():
                    sel.select_by_value(opt.get_attribute("value"))
                    time.sleep(0.8)
                    break
    except Exception:
        pass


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
        fir_no = cells[1].strip()
        if not fir_no:
            continue
        out.append(
            {
                "district_name": (cells[8] or district).strip(),
                "police_station": ps_label.strip(),
                "fir_no": fir_no,
                "fir_date": parse_fir_date_iso(cells[2]),
                "complainant": cells[3],
                "address": cells[4],
                "accused": cells[5],
                "sections": cells[7] or "Unknown",
                "incident_date": parse_fir_date_iso(cells[9]) if cells[9] else "",
                "place_of_occurrence_gr": "",
                "latitude": None,
                "longitude": None,
            }
        )
    return out


def fetch_station_rows(drv, district: str, ps_val: str, ps_label: str) -> List[Dict]:
    last_err = None
    for attempt in range(1, MAX_RETRIES_PER_PS + 1):
        try:
            drv.get(SCRB_URL)
            WebDriverWait(drv, 30).until(EC.presence_of_element_located((By.TAG_NAME, "select")))
            select_district(drv, district)
            dd, _ = find_select_by_option(drv, district)
            Select(find_ps_select(drv, dd)).select_by_value(ps_val)
            time.sleep(0.5)
            find_search_btn(drv).click()
            WebDriverWait(drv, 90).until(
                lambda d: (
                    "no record" in d.page_source.lower()
                    or len(d.find_elements(By.CSS_SELECTOR, "table#example tbody tr")) > 0
                )
            )
            time.sleep(1.2)
            expand_datatables_if_paginated(drv)
            rows = parse_table(drv.page_source, district, ps_label)
            return rows
        except Exception as exc:
            last_err = exc
            print(f"      [RETRY {attempt}/{MAX_RETRIES_PER_PS}] {ps_label}: {exc}")
            time.sleep(2.5 * attempt)
    raise RuntimeError(f"Failed after {MAX_RETRIES_PER_PS} attempts: {last_err}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PUBLIC_DATA_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Load existing 4-part dedup keys from Supabase (+ valid 4-part keys from local cache)
    existing_keys = fetch_existing_supabase_keys()
    if KNOWN_KEYS_JSON.exists():
        try:
            local_keys = json.loads(KNOWN_KEYS_JSON.read_text(encoding="utf-8"))
            for lk in local_keys:
                # Only trust new 4-part keys (ignore legacy 3-part keys that omitted police_station!)
                if isinstance(lk, str) and lk.count("|") >= 3:
                    existing_keys.add(lk)
        except Exception:
            pass
    print(f"[INFO] Loaded {len(existing_keys)} unique 4-part existing FIR keys from Supabase + cache.")

    geo_cache: Dict[str, Dict] = {}
    if GEO_CACHE_JSON.exists():
        try:
            geo_cache = json.loads(GEO_CACHE_JSON.read_text(encoding="utf-8"))
        except Exception:
            geo_cache = {}

    # 2. Crawl all police stations for DISTRICT & sync each station immediately
    drv = build_driver()
    total_fetched = 0
    total_inserted = 0
    total_skipped_db = 0
    total_geocoded = 0
    failed_stations: List[str] = []
    geo_done = 0

    try:
        drv.get(SCRB_URL)
        WebDriverWait(drv, 30).until(EC.presence_of_element_located((By.TAG_NAME, "select")))
        matched_district = select_district(drv, DISTRICT)
        d_el, _ = find_select_by_option(drv, matched_district)
        stations = valid_options(find_ps_select(drv, d_el))
        print(f"[INFO] Found {len(stations)} police stations for {matched_district}")

        for idx, (val, label) in enumerate(stations, start=1):
            print(f"  ({idx}/{len(stations)}) Crawling {label}...")
            try:
                parsed = fetch_station_rows(drv, matched_district, val, label)
                total_fetched += len(parsed)

                new_for_ps: List[Dict] = []
                for rec in parsed:
                    k = make_key(rec["district_name"], rec["police_station"], rec["fir_no"], rec["fir_date"])
                    if k not in existing_keys:
                        existing_keys.add(k)
                        new_for_ps.append(rec)

                # Geocode new records for this station (capped per run)
                for rec in new_for_ps:
                    q = clean_address_query(
                        rec.get("address", ""),
                        rec.get("police_station", ""),
                        rec.get("district_name", ""),
                    )
                    qk = q.lower()
                    if qk in geo_cache:
                        lat, lon = geo_cache[qk].get("lat"), geo_cache[qk].get("lon")
                    elif geo_done < MAX_GEOCODE:
                        lat, lon = geocode(q, geo_cache)
                        geo_done += 1
                    else:
                        lat, lon = None, None
                    if lat is not None and lon is not None:
                        rec["latitude"] = lat
                        rec["longitude"] = lon
                        rec["place_of_occurrence_gr"] = f"{lat},{lon}"
                        total_geocoded += 1

                # Immediate per-station flush to Supabase
                ins_cnt, skip_cnt = insert_supabase_batch(new_for_ps)
                total_inserted += ins_cnt
                total_skipped_db += skip_cnt
                print(
                    f"      scraped={len(parsed)} | new={len(new_for_ps)} | "
                    f"inserted={ins_cnt} | db_skipped={skip_cnt}"
                )
            except Exception as exc:
                failed_stations.append(label)
                print(f"      [ERROR] Station failed {label}: {exc}")
            time.sleep(1.0)
    finally:
        drv.quit()

    # 3. Persist GPS cache, 4-part known keys & Vite public/data/meta.json
    GEO_CACHE_JSON.write_text(json.dumps(geo_cache, ensure_ascii=False), encoding="utf-8")
    KNOWN_KEYS_JSON.write_text(json.dumps(sorted(existing_keys), ensure_ascii=False), encoding="utf-8")
    meta = {
        "district": DISTRICT,
        "last_updated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "total_scraped_last_run": total_fetched,
        "total_known_keys": len(existing_keys),
        "new_added_last_run": total_inserted,
        "skipped_duplicates_last_run": total_skipped_db,
        "new_geocoded_last_run": total_geocoded,
        "failed_stations": failed_stations,
        "cached_locations": sum(1 for v in geo_cache.values() if v.get("lat") is not None),
        "source": SCRB_URL,
    }
    META_JSON.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"[DONE] Summary: {meta}")


if __name__ == "__main__":
    main()
