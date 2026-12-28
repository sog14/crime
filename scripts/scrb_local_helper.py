#!/usr/bin/env python3
"""
Local Step-by-Step SCRB Bihar Auto FIR Downloader Helper
========================================================
Runs on http://127.0.0.1:5055 so your CrimeInsight web app (sog14.github.io/crime)
can perform the EXACT same step-by-step automatic Chrome download as the Desktop App!

Zero Flask/FastAPI needed — uses only Python stdlib + selenium.
"""

import json
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

HOST = "127.0.0.1"
PORT = 5055
SCRB_URL = "https://scrb.bihar.gov.in/FIRiew.aspx"
DOWNLOAD_DIR = Path.home() / "Downloads" / "SCRB_FIRs"

JOBS: Dict[str, Dict] = {}
JOBS_LOCK = threading.Lock()


def update_job(job_id: str, **kwargs):
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id].update(kwargs)
            JOBS[job_id]["updated_at"] = time.time()


def norm_text(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").strip().lower())


def norm_ps(s: str) -> str:
    cleaned = re.sub(r"\b(p\.?s\.?|police\s*station|thana)\b", "", str(s or ""), flags=re.I)
    return norm_text(cleaned)


def build_driver(download_dir: Path, headless: bool = False) -> webdriver.Chrome:
    download_dir.mkdir(parents=True, exist_ok=True)
    opts = Options()
    if headless:
        opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--window-size=1280,860")
    prefs = {
        "download.default_directory": str(download_dir.resolve()),
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "plugins.always_open_pdf_externally": True,
        "safebrowsing.enabled": True,
    }
    opts.add_experimental_option("prefs", prefs)
    opts.add_experimental_option("detach", True)  # Leave browser open so user can see the FIR
    drv = webdriver.Chrome(options=opts)
    drv.set_page_load_timeout(120)
    return drv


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
    raise RuntimeError("Search button not found on FIRiew.aspx.")


def select_district(drv, district: str) -> str:
    dist_el, matched_label = find_select_by_option(drv, district)
    if dist_el is None:
        raise RuntimeError(f"District '{district}' not found on SCRB website.")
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


def run_fir_download(job_id: str, district: str, ps_name: str, fir_no: str, year: Optional[str]):
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    before_files = set(p.name for p in DOWNLOAD_DIR.iterdir())

    query_fir = str(fir_no or "").strip()
    if year and year != "ALL Years" and "/" not in query_fir:
        query_fir = f"{query_fir}/{str(year)[-2:]}"

    try:
        update_job(job_id, status="running", step="1/5", message=f"Opening SCRB Bihar for FIR {query_fir}...")
        drv = build_driver(DOWNLOAD_DIR, headless=False)

        drv.get(SCRB_URL)
        WebDriverWait(drv, 30).until(EC.presence_of_element_located((By.TAG_NAME, "select")))

        update_job(job_id, step="2/5", message=f"Selecting District '{district}'...")
        matched_dist = select_district(drv, district)

        if ps_name:
            update_job(job_id, step="3/5", message=f"Selecting Police Station '{ps_name}'...")
            dist_el, _ = find_select_by_option(drv, matched_dist)
            ps_el = find_ps_select(drv, dist_el)
            target_ps = norm_ps(ps_name)
            matched = False
            for val, lbl in valid_options(ps_el):
                if norm_ps(lbl) == target_ps or target_ps in norm_ps(lbl) or norm_ps(lbl) in target_ps:
                    Select(ps_el).select_by_value(val)
                    matched = True
                    break
            if not matched:
                update_job(job_id, message=f"PS '{ps_name}' exact match not found; continuing search...")
            time.sleep(0.6)

        update_job(job_id, step="4/5", message=f"Entering FIR '{query_fir}' & clicking Search...")
        # Click "FIR Number" radio button if present
        for r in drv.find_elements(By.XPATH, "//input[@type='radio']"):
            rid = (r.get_attribute("id") or "").lower()
            lbl_txt = ""
            try:
                lbl_el = drv.find_element(By.XPATH, f"//label[@for='{r.get_attribute('id')}']")
                lbl_txt = lbl_el.text.lower()
            except Exception:
                pass
            if "fir" in rid or "fir number" in lbl_txt or "fir no" in lbl_txt:
                drv.execute_script("arguments[0].click();", r)
                time.sleep(0.4)
                break

        # Type FIR No. into visible text input if present
        text_inputs = [inp for inp in drv.find_elements(By.XPATH, "//input[@type='text']") if inp.is_displayed()]
        if text_inputs:
            box = text_inputs[-1]
            box.clear()
            box.send_keys(query_fir)

        find_search_btn(drv).click()
        WebDriverWait(drv, 60).until(
            lambda d: 'id="example"' in d.page_source
            or "id='example'" in d.page_source
            or "no record" in d.page_source.lower()
        )
        time.sleep(1.5)

        update_job(job_id, step="5/5", message=f"Scanning results for FIR '{query_fir}'...")
        rows = drv.find_elements(By.XPATH, "//table[@id='example']//tbody/tr")
        target_row = None
        norm_q = re.sub(r"\s+", "", query_fir.lower())
        base_q = norm_q.split("/")[0]
        yr_short = str(year)[-2:] if year and str(year).isdigit() else ""

        for tr in rows:
            txt = re.sub(r"\s+", "", tr.text.lower())
            if norm_q in txt or (base_q and base_q in txt and (not yr_short or yr_short in txt)):
                target_row = tr
                break
        if target_row is None and rows:
            target_row = rows[0]

        if target_row is None:
            update_job(job_id, status="error", message=f"FIR '{query_fir}' not found on SCRB website.")
            return

        # Highlight & scroll to exact row
        drv.execute_script(
            "arguments[0].scrollIntoView({behavior:'smooth', block:'center'});"
            "arguments[0].style.outline='3px solid #10b981';"
            "arguments[0].style.backgroundColor='#d1fae5';",
            target_row,
        )

        clickables = target_row.find_elements(
            By.XPATH, ".//a[@href] | .//input[@type='image' or @type='submit' or @type='button'] | .//button"
        )
        valid_clicks = []
        for el in clickables:
            if el.tag_name.lower() == "a":
                href = (el.get_attribute("href") or "").strip().lower()
                if not href or href == "#" or href.startswith("javascript:void"):
                    continue
            valid_clicks.append(el)

        if valid_clicks:
            best = next(
                (
                    el for el in valid_clicks
                    if re.search(
                        r"pdf|download|view|fir",
                        (el.get_attribute("href") or "") + " " + (el.text or "") + " " + (el.get_attribute("title") or ""),
                        re.I,
                    )
                ),
                valid_clicks[0],
            )
            drv.execute_script("arguments[0].click();", best)
            # Wait briefly for file download to finish
            saved_file = ""
            for _ in range(15):
                time.sleep(1.0)
                new_files = [
                    p.name for p in DOWNLOAD_DIR.iterdir()
                    if p.name not in before_files and not p.name.endswith(".crdownload")
                ]
                if new_files:
                    saved_file = str(DOWNLOAD_DIR / new_files[0])
                    break
            if saved_file:
                update_job(job_id, status="done", file=saved_file, message=f"Downloaded automatically to: {saved_file}")
            else:
                update_job(
                    job_id,
                    status="done",
                    message=f"Download clicked automatically! Check Chrome or {DOWNLOAD_DIR}.",
                )
        else:
            update_job(
                job_id,
                status="done",
                message="FIR found and highlighted in green inside Chrome (SCRB has no PDF link attached to this row).",
            )
    except Exception as exc:
        update_job(job_id, status="error", message=str(exc))


class HelperHandler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, payload: Dict):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._send_json(200, {"ok": True})

    def do_GET(self):
        if self.path == "/health":
            self._send_json(200, {"ok": True, "download_dir": str(DOWNLOAD_DIR)})
            return
        if self.path.startswith("/status/"):
            job_id = self.path.split("/status/", 1)[1].strip()
            with JOBS_LOCK:
                job = JOBS.get(job_id)
            if not job:
                self._send_json(404, {"status": "error", "message": "Job not found."})
                return
            self._send_json(200, job)
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        if self.path != "/download":
            self._send_json(404, {"error": "Not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            data = json.loads(raw or "{}")
            district = str(data.get("district", "")).strip()
            ps_name = str(data.get("police_station", "")).strip()
            fir_no = str(data.get("fir_no", "")).strip()
            year = str(data.get("year", "")).strip() or None
            if not district or not fir_no:
                self._send_json(400, {"error": "district and fir_no are required"})
                return
            job_id = uuid.uuid4().hex[:12]
            with JOBS_LOCK:
                JOBS[job_id] = {
                    "job_id": job_id,
                    "status": "running",
                    "step": "0/5",
                    "message": "Starting Chrome automation...",
                    "file": "",
                    "updated_at": time.time(),
                }
            t = threading.Thread(
                target=run_fir_download,
                args=(job_id, district, ps_name, fir_no, year),
                daemon=True,
            )
            t.start()
            self._send_json(200, {"ok": True, "job_id": job_id})
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})

    def log_message(self, fmt, *args):
        print(f"[SCRB Helper] {fmt % args}")


if __name__ == "__main__":
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    print("=" * 60)
    print("SCRB Bihar Local Auto-FIR Downloader Helper is RUNNING!")
    print(f"Listening on : http://{HOST}:{PORT}")
    print(f"Downloads to : {DOWNLOAD_DIR}")
    print("Keep this window minimized while using CrimeInsight web app.")
    print("=" * 60)
    server = ThreadingHTTPServer((HOST, PORT), HelperHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
