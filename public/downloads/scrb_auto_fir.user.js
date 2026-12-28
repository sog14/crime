// ==UserScript==
// @name         SCRB Bihar Auto FIR Downloader
// @namespace    https://sog14.github.io/crime/
// @version      1.0
// @description  Automatically selects District, Police Station, searches the requested FIR on scrb.bihar.gov.in, and clicks Download when redirected from Crime Analytics.
// @author       sog14/crime
// @match        https://scrb.bihar.gov.in/FIRiew.aspx*
// @grant        none
// @run-at       document-idle
// ==/UserScript==

(function () {
  'use strict';

  const JOB_KEY = 'scrb_auto_fir_job_v1';
  const JOB_TTL_MS = 120000; // 2 minutes

  const norm = (s) =>
    String(s || '')
      .toLowerCase()
      .replace(/[^a-z0-9]/g, '');

  const normPS = (s) =>
    norm(String(s || '').replace(/\b(p\.?s\.?|police\s*station|thana)\b/gi, ''));

  const normFIR = (s) =>
    String(s || '')
      .toLowerCase()
      .trim()
      .replace(/\s+/g, '')
      .replace(/\/20(\d{2})\b/, '/$1')
      .split('/')
      .map((p) => p.replace(/^0+/, '') || '0')
      .join('/');

  function saveJob(job) {
    try {
      sessionStorage.setItem(JOB_KEY, JSON.stringify(job));
    } catch (_) {}
  }

  function loadJob() {
    try {
      const raw = sessionStorage.getItem(JOB_KEY);
      if (!raw) return null;
      const job = JSON.parse(raw);
      if (!job || Date.now() - (job.startedAt || 0) > JOB_TTL_MS) {
        sessionStorage.removeItem(JOB_KEY);
        return null;
      }
      return job;
    } catch (_) {
      return null;
    }
  }

  function clearJob() {
    try {
      sessionStorage.removeItem(JOB_KEY);
    } catch (_) {}
  }

  function showBanner(text, type = 'info') {
    let el = document.getElementById('scrb-auto-fir-banner');
    if (!el) {
      el = document.createElement('div');
      el.id = 'scrb-auto-fir-banner';
      el.style.cssText = [
        'position:fixed',
        'top:14px',
        'right:14px',
        'z-index:2147483647',
        'max-width:380px',
        'padding:12px 16px',
        'border-radius:12px',
        'font-family:system-ui,-apple-system,sans-serif',
        'font-size:13px',
        'font-weight:600',
        'line-height:1.4',
        'box-shadow:0 10px 25px rgba(0,0,0,0.22)',
        'display:flex',
        'align-items:flex-start',
        'gap:10px',
        'border:1px solid transparent',
      ].join(';');
      document.body.appendChild(el);
    }

    const palette = {
      info: ['#0f172a', '#ffffff', '#334155'],
      ok: ['#065f46', '#ecfdf5', '#10b981'],
      warn: ['#78350f', '#fffbeb', '#f59e0b'],
      err: ['#7f1d1d', '#fef2f2', '#ef4444'],
    }[type] || ['#0f172a', '#ffffff', '#334155'];

    el.style.background = palette[0];
    el.style.color = palette[1];
    el.style.borderColor = palette[2];
    el.innerHTML = '';

    const msg = document.createElement('div');
    msg.style.flex = '1';
    msg.textContent = text;

    const closeBtn = document.createElement('button');
    closeBtn.textContent = '×';
    closeBtn.title = 'Cancel & close';
    closeBtn.style.cssText =
      'background:transparent;border:none;color:inherit;font-size:18px;line-height:1;cursor:pointer;padding:0 2px;opacity:0.8;';
    closeBtn.onclick = () => {
      clearJob();
      el.remove();
    };

    el.appendChild(msg);
    el.appendChild(closeBtn);
  }

  function findSelect(kind) {
    const selects = Array.from(document.querySelectorAll('select'));
    if (kind === 'district') {
      return (
        selects.find((s) => /dist/i.test(s.id + ' ' + s.name)) ||
        selects[0] ||
        null
      );
    }
    if (kind === 'ps') {
      return (
        selects.find((s) =>
          /(police|station|thana|\bps\b|ddlps|ddl_ps)/i.test(s.id + ' ' + s.name)
        ) ||
        selects[1] ||
        null
      );
    }
    return null;
  }

  function findBestOption(select, target, isPS) {
    const opts = Array.from(select.options || []).filter((o) => {
      const t = (o.text || '').trim().toLowerCase();
      return o.value && t && !/^(select|--|all|choose)/.test(t);
    });
    const tNorm = isPS ? normPS(target) : norm(target);
    const tRaw = norm(target);

    // 1. Exact normalized match
    let match = opts.find((o) => (isPS ? normPS(o.text) : norm(o.text)) === tNorm);
    if (match) return match;

    // 2. Exact raw match
    match = opts.find((o) => norm(o.text) === tRaw || norm(o.value) === tRaw);
    if (match) return match;

    // 3. Contains match
    match = opts.find((o) => {
      const oNorm = isPS ? normPS(o.text) : norm(o.text);
      return oNorm.includes(tNorm) || tNorm.includes(oNorm);
    });
    return match || null;
  }

  function findSearchButton() {
    const btns = Array.from(
      document.querySelectorAll('input[type="submit"], input[type="button"], button')
    );
    return (
      btns.find((b) => {
        const label = ((b.value || '') + ' ' + (b.textContent || '') + ' ' + (b.id || '')).toLowerCase();
        return /search|view|show|submit|get|find/.test(label);
      }) || null
    );
  }

  function tryFindAndDownloadFIR(targetFir) {
    const table =
      document.querySelector('table#example') ||
      Array.from(document.querySelectorAll('table')).find((t) =>
        /fir\s*no/i.test(t.textContent || '')
      );
    if (!table) return { state: 'waiting' };

    const rows = Array.from(table.querySelectorAll('tbody tr, tr'));
    const targetNorm = normFIR(targetFir);
    const targetRaw = norm(targetFir);

    let matchedRow = null;
    for (const row of rows) {
      const cells = Array.from(row.querySelectorAll('td'));
      if (cells.length < 2) continue;
      // Check FIR NO. cell (typically column index 1) and also full row text fallback
      const firCellText = (cells[1]?.textContent || '').trim();
      const anyCellMatch = cells.slice(0, 3).some((c) => {
        const txt = (c.textContent || '').trim();
        return txt && (normFIR(txt) === targetNorm || norm(txt) === targetRaw);
      });
      if (
        anyCellMatch ||
        normFIR(firCellText) === targetNorm ||
        (firCellText && normFIR(firCellText).includes(targetNorm))
      ) {
        matchedRow = row;
        break;
      }
    }

    if (!matchedRow) {
      if (rows.length > 5) return { state: 'not_found' };
      return { state: 'waiting' };
    }

    matchedRow.scrollIntoView({ behavior: 'smooth', block: 'center' });
    matchedRow.style.outline = '3px solid #10b981';
    matchedRow.style.backgroundColor = '#d1fae5';

    // Look for a direct download / view link or button inside the matched row
    const clickables = Array.from(
      matchedRow.querySelectorAll('a[href], input[type="submit"], input[type="button"], input[type="image"], button')
    ).filter((el) => {
      if (el.tagName === 'A') {
        const href = (el.getAttribute('href') || '').trim().toLowerCase();
        return href && href !== '#' && !href.startsWith('javascript:void');
      }
      return true;
    });

    if (clickables.length > 0) {
      // Prefer PDF / download links
      const best =
        clickables.find((el) =>
          /pdf|download|view|fir/i.test(
            (el.getAttribute('href') || '') + ' ' + (el.textContent || '') + ' ' + (el.title || '') + ' ' + (el.value || '')
          )
        ) || clickables[0];
      best.click();
      return { state: 'downloaded', element: best };
    }

    return { state: 'highlighted_no_link' };
  }

  function runJob() {
    const params = new URLSearchParams(window.location.search);
    const urlDist = params.get('auto_dist');
    const urlPS = params.get('auto_ps');
    const urlFIR = params.get('auto_fir');

    let job = loadJob();
    if (urlDist && urlPS && urlFIR) {
      job = {
        dist: urlDist.trim(),
        ps: urlPS.trim(),
        fir: urlFIR.trim(),
        step: 'district',
        startedAt: Date.now(),
      };
      saveJob(job);
      // Clean URL params visually without reloading so postbacks stay neat
      try {
        window.history.replaceState({}, document.title, window.location.pathname);
      } catch (_) {}
    }

    if (!job) return;

    if (job.step === 'district') {
      showBanner(`Step 1/4: Selecting District "${job.dist}"...`, 'info');
      const distSel = findSelect('district');
      if (!distSel) {
        showBanner('Could not find District dropdown on SCRB page.', 'err');
        clearJob();
        return;
      }
      const opt = findBestOption(distSel, job.dist, false);
      if (!opt) {
        showBanner(`District "${job.dist}" not found in SCRB dropdown.`, 'err');
        clearJob();
        return;
      }
      if (distSel.value === opt.value) {
        job.step = 'ps';
        saveJob(job);
      } else {
        job.step = 'ps';
        saveJob(job);
        distSel.value = opt.value;
        distSel.dispatchEvent(new Event('change', { bubbles: true }));
        // If ASP.NET didn't auto-postback within 2s, proceed to PS step manually
        setTimeout(runJob, 1800);
        return;
      }
    }

    if (job.step === 'ps') {
      showBanner(`Step 2/4: Waiting for Police Station "${job.ps}"...`, 'info');
      let tries = 0;
      const pollPS = setInterval(() => {
        tries += 1;
        const psSel = findSelect('ps');
        if (psSel && psSel.options && psSel.options.length > 1) {
          const opt = findBestOption(psSel, job.ps, true);
          if (opt) {
            clearInterval(pollPS);
            job.step = 'search';
            saveJob(job);
            psSel.value = opt.value;
            psSel.dispatchEvent(new Event('change', { bubbles: true }));
            setTimeout(() => {
              const current = loadJob();
              if (current && current.step === 'search') {
                runSearchStep(current);
              }
            }, 1400);
            return;
          }
        }
        if (tries >= 20) {
          clearInterval(pollPS);
          showBanner(`Police Station "${job.ps}" not found in SCRB dropdown.`, 'err');
          clearJob();
        }
      }, 600);
      return;
    }

    if (job.step === 'search') {
      runSearchStep(job);
      return;
    }

    if (job.step === 'download') {
      showBanner(`Step 4/4: Searching table for FIR "${job.fir}"...`, 'info');
      let tries = 0;
      const pollTable = setInterval(() => {
        tries += 1;
        const res = tryFindAndDownloadFIR(job.fir);
        if (res.state === 'downloaded') {
          clearInterval(pollTable);
          clearJob();
          showBanner(`FIR "${job.fir}" found — download triggered!`, 'ok');
        } else if (res.state === 'highlighted_no_link') {
          clearInterval(pollTable);
          clearJob();
          showBanner(
            `FIR "${job.fir}" located and highlighted in green (SCRB has no direct PDF link attached to this row).`,
            'warn'
          );
        } else if (res.state === 'not_found') {
          clearInterval(pollTable);
          clearJob();
          showBanner(
            `Table loaded, but FIR "${job.fir}" was not found under "${job.ps}". Please verify the FIR number.`,
            'warn'
          );
        } else if (tries >= 35) {
          clearInterval(pollTable);
          clearJob();
          showBanner(`Timed out waiting for SCRB results for FIR "${job.fir}".`, 'err');
        }
      }, 700);
    }
  }

  function runSearchStep(job) {
    showBanner(`Step 3/4: Clicking Search for FIR "${job.fir}"...`, 'info');
    const btn = findSearchButton();
    if (!btn) {
      // Maybe SCRB auto-loads the table on PS change!
      job.step = 'download';
      saveJob(job);
      runJob();
      return;
    }
    job.step = 'download';
    saveJob(job);
    btn.click();
    // In case search uses AJAX without full reload, check table shortly after
    setTimeout(() => {
      const current = loadJob();
      if (current && current.step === 'download') {
        runJob();
      }
    }, 1500);
  }

  // Start after DOM is ready
  setTimeout(runJob, 400);
})();
