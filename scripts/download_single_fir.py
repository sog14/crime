#!/usr/bin/env python3
"""
Automatic Single-FIR Downloader from https://scrb.bihar.gov.in/FIRiew.aspx
==========================================================================
Triggered by the "Auto-Download Official FIR" button in CrimeInsight Report tab.
- Selects District -> Police Station -> FIR Number radio -> enters FIR No. -> Searches.
- Automatically downloads the official FIR file/PDF into public/downloads/.
- If SCRB only renders inline details with no PDF link, saves a clean HTML record card.
- Updates public/downloads/index.json so future clicks open the file instantly.
"""

import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Tuple

from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

SCRB_URL = "https://scrb.bihar.gov.in/FIRiew.aspx"
DISTRICT = os.getenv("DL_DISTRICT", "Sitamarhi").strip()
PS_NAME = os.getenv("DL_PS", "").strip()
FIR_NO = os.getenv("DL_FIR_NO", "").strip()
YEAR = os.getenv("DL_YEAR", "").strip()

OUT_DIR = Path("public/downloads").resolve()
INDEX_JSON = OUT_DIR / "index.json"


def safe_slug(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", text.strip()).strip("_") or "fir"


def fir_lookup_key(district: str, ps: str, fir_no: str) -> str:
    norm = lambda s: re.sub(r"\s+", "", str(s or "").strip().lower())
    return f"{norm(district)}|{norm(ps)}|{norm(fir_no)}"


def build_driver() -> webdriver.Chrome:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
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
    prefs = {
        "download.default_directory": str(OUT_DIR),
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "plugins.always_open_pdf_externally": True,
    }
    opts.add_experimental_option("prefs", prefs)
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
        raise RuntimeError(f"District '{district}' not found on SCRB portal.")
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


def update_index(key: str, rel_file: str, status: str):
    data = {}
    if INDEX_JSON.exists():
        try:
            data = json.loads(INDEX_JSON.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data[key] = {
        "file": rel_file,
        "status": status,
        "district": DISTRICT,
        "police_station": PS_NAME,
        "fir_no": FIR_NO,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
    }
    INDEX_JSON.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def main():
    if not FIR_NO:
        raise SystemExit("DL_FIR_NO is required.")

    query_fir = FIR_NO
    if YEAR and "/" not in query_fir:
        query_fir = f"{query_fir}/{YEAR[-2:]}"

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    before_files = {p.name for p in OUT_DIR.iterdir()}
    stem = safe_slug(f"{DISTRICT}_{PS_NAME}_{query_fir}")
    key = fir_lookup_key(DISTRICT, PS_NAME, FIR_NO)

    drv = build_driver()
    try:
        print(f"[INFO] Searching SCRB for FIR '{query_fir}' ({DISTRICT} / {PS_NAME})...")
        drv.get(SCRB_URL)
        WebDriverWait(drv, 30).until(EC.presence_of_element_located((By.TAG_NAME, "select")))
        select_district(drv, DISTRICT)

        if PS_NAME:
            dist_el = find_select_by_option(drv, DISTRICT)
            ps_el = find_ps_select(drv, dist_el)
            for val, lbl in valid_options(ps_el):
                if lbl.strip().lower() == PS_NAME.strip().lower():
                    Select(ps_el).select_by_value(val)
                    break
            time.sleep(0.6)

        # Select FIR Number radio button
        for r in drv.find_elements(By.XPATH, "//input[@type='radio']"):
            rid = (r.get_attribute("id") or "").lower()
            lbl_txt = ""
            try:
                lbl_txt = drv.find_element(By.XPATH, f"//label[@for='{r.get_attribute('id')}']").text.lower()
            except Exception:
                pass
            if "fir" in rid or "fir number" in lbl_txt or "fir no" in lbl_txt:
                drv.execute_script("arguments[0].click();", r)
                time.sleep(0.4)
                break

        # Type FIR Number
        inputs = [inp for inp in drv.find_elements(By.XPATH, "//input[@type='text']") if inp.is_displayed()]
        if inputs:
            inputs[-1].clear()
            inputs[-1].send_keys(query_fir)

        find_search_btn(drv).click()
        WebDriverWait(drv, 45).until(
            lambda d: 'id="example"' in d.page_source or "no record" in d.page_source.lower()
        )
        time.sleep(1.5)

        rows = drv.find_elements(By.XPATH, "//table[@id='example']//tbody/tr")
        norm_q = re.sub(r"\s+", "", query_fir.lower())
        base_q = norm_q.split("/")[0]
        target_row = None
        for tr in rows:
            txt = re.sub(r"\s+", "", tr.text.lower())
            if norm_q in txt or (base_q and base_q in txt and (not YEAR or YEAR[-2:] in txt)):
                target_row = tr
                break
        if target_row is None and rows:
            target_row = rows[0]

        if target_row is None:
            update_index(key, "", "not_found")
            print(f"[WARN] FIR '{query_fir}' not found on SCRB portal.")
            return

        # Try clicking official download link/button if present in the row
        clickables = target_row.find_elements(
            By.XPATH, ".//a | .//input[@type='image' or @type='submit' or @type='button'] | .//button"
        )
        downloaded_name = None
        if clickables:
            drv.execute_script("arguments[0].click();", clickables[0])
            for _ in range(25):
                time.sleep(1.0)
                cur = {p.name for p in OUT_DIR.iterdir()}
                new_files = [f for f in (cur - before_files) if not f.endswith(".crdownload") and f != "index.json"]
                if new_files:
                    downloaded_name = new_files[0]
                    break

        if downloaded_name:
            src_path = OUT_DIR / downloaded_name
            ext = src_path.suffix or ".pdf"
            final_name = f"{stem}{ext}"
            final_path = OUT_DIR / final_name
            src_path.replace(final_path)
            update_index(key, f"./downloads/{final_name}", "pdf_downloaded")
            print(f"[DONE] Official FIR downloaded: {final_path}")
        else:
            # Fallback: save formatted official row snapshot HTML
            row_html = target_row.get_attribute("innerHTML")
            snap_name = f"{stem}.html"
            snap_path = OUT_DIR / snap_name
            snap_path.write_text(
                f"<!doctype html><html><head><meta charset='utf-8'><title>FIR {query_fir}</title>"
                f"<style>body{{font-family:Segoe UI,sans-serif;padding:24px;}}table{{border-collapse:collapse;width:100%;}}"
                f"td,th{{border:1px solid #cbd5e1;padding:8px;text-align:left;}}</style></head>"
                f"<body><h2>Bihar SCRB FIR Record — {query_fir}</h2>"
                f"<p><b>District:</b> {DISTRICT} &nbsp;|&nbsp; <b>Police Station:</b> {PS_NAME}</p>"
                f"<table><tr>{row_html}</tr></table>"
                f"<p style='color:#64748b;font-size:12px;'>Fetched automatically from {SCRB_URL}. "
                f"Note: Portal did not expose a direct PDF download link for this row.</p></body></html>",
                encoding="utf-8",
            )
            update_index(key, f"./downloads/{snap_name}", "html_snapshot")
            print(f"[DONE] Saved SCRB FIR record snapshot: {snap_path}")
    finally:
        drv.quit()


if __name__ == "__main__":
    main()
