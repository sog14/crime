import React, { useState, useEffect } from 'react';
import { Download, RefreshCw, CheckCircle2, AlertCircle, Printer, X, ExternalLink, Zap, Server } from 'lucide-react';
import { format } from 'date-fns';
import { FIRData } from '../types';
import { flexibleParseDate } from '../utils/crimeUtils';

const GH_OWNER = 'sog14';
const GH_REPO = 'crime';
const GH_WORKFLOW = 'download_fir.yml';
const GH_BRANCH = 'main';
const TOKEN_KEY = 'sog14_crime_gh_token';
const SCRB_BASE_URL = 'https://scrb.bihar.gov.in/FIRiew.aspx';

function lookupKey(district: string, ps: string, firNo: string): string {
  const norm = (s: string) => String(s || '').trim().toLowerCase().replace(/\s+/g, '');
  return `${norm(district)}|${norm(ps)}|${norm(firNo)}`;
}

interface FIRDownloadModalProps {
  fir: FIRData;
  onClose: () => void;
}

export function FIRDownloadModal({ fir, onClose }: FIRDownloadModalProps) {
  const [status, setStatus] = useState<string>('');
  const [kind, setKind] = useState<'idle' | 'running' | 'ok' | 'err'>('idle');
  const [cachedUrl, setCachedUrl] = useState<string>('');
  const [isBusy, setIsBusy] = useState(false);

  const key = lookupKey(fir.district, fir.policeStation, fir.firNo);
  const scrbAutoUrl = `${SCRB_BASE_URL}?auto_dist=${encodeURIComponent(fir.district || '')}&auto_ps=${encodeURIComponent(fir.policeStation || '')}&auto_fir=${encodeURIComponent(fir.firNo || '')}`;

  const checkIndex = async (): Promise<string | null> => {
    try {
      const r = await fetch(`./downloads/index.json?t=${Date.now()}`);
      if (!r.ok) return null;
      const idx = await r.json();
      const entry = idx[key];
      if (entry && entry.file) {
        setCachedUrl(entry.file);
        return entry.file;
      }
      if (entry && entry.status === 'not_found') {
        setKind('err');
        setStatus('Last server check did not find this FIR.');
      }
    } catch {
      // index not yet generated
    }
    return null;
  };

  useEffect(() => {
    checkIndex();
  }, [key]);

  const handleDirectSCRBRedirect = () => {
    if (cachedUrl) {
      window.open(cachedUrl, '_blank', 'noopener,noreferrer');
      setKind('ok');
      setStatus('Opened previously cached official SCRB FIR copy.');
      return;
    }
    window.open(scrbAutoUrl, '_blank', 'noopener,noreferrer');
    setKind('ok');
    setStatus(
      `Redirected to SCRB Bihar for FIR ${fir.firNo} (${fir.policeStation}, ${fir.district}). With the Auto-Download Userscript installed, District, PS, Search & Download run automatically.`
    );
  };

  const handleServerFallback = async () => {
    const existing = cachedUrl || (await checkIndex());
    if (existing) {
      window.open(existing, '_blank', 'noopener,noreferrer');
      setKind('ok');
      setStatus('Opened previously downloaded official SCRB FIR copy.');
      return;
    }

    let token = localStorage.getItem(TOKEN_KEY) || '';
    if (!token) {
      const entered = window.prompt(
        'Enter your GitHub Fine-Grained Token (Actions: Read & Write) for sog14/crime.\n' +
          'Saved ONLY in this browser (localStorage):',
        ''
      );
      if (!entered || !entered.trim()) return;
      token = entered.trim();
      localStorage.setItem(TOKEN_KEY, token);
    }

    setIsBusy(true);
    setKind('running');
    setStatus(`Starting GitHub Actions fallback for FIR ${fir.firNo}...`);

    const firYear = fir.year ? String(fir.year) : '';
    try {
      const res = await fetch(
        `https://api.github.com/repos/${GH_OWNER}/${GH_REPO}/actions/workflows/${GH_WORKFLOW}/dispatches`,
        {
          method: 'POST',
          headers: {
            Accept: 'application/vnd.github+json',
            Authorization: `Bearer ${token}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({
            ref: GH_BRANCH,
            inputs: {
              district: fir.district,
              police_station: fir.policeStation,
              fir_no: fir.firNo,
              year: firYear,
            },
          }),
        }
      );

      if (res.status !== 204) {
        const msg = await res.text();
        throw new Error(`GitHub API ${res.status}: ${msg.slice(0, 140)}`);
      }

      setStatus('Server fallback started in GitHub Actions! Polling for completion...');
      let attempts = 0;
      const timer = window.setInterval(async () => {
        attempts += 1;
        try {
          const r = await fetch(
            `https://api.github.com/repos/${GH_OWNER}/${GH_REPO}/actions/workflows/${GH_WORKFLOW}/runs?per_page=1`,
            {
              headers: {
                Accept: 'application/vnd.github+json',
                Authorization: `Bearer ${token}`,
              },
            }
          );
          const data = await r.json();
          const run = data?.workflow_runs?.[0];
          if (run && run.status === 'completed') {
            window.clearInterval(timer);
            if (run.conclusion === 'success') {
              setStatus('Download committed! Waiting for GitHub Pages to serve file...');
              let tries = 0;
              const waitPages = window.setInterval(async () => {
                tries += 1;
                const url = await checkIndex();
                if (url) {
                  window.clearInterval(waitPages);
                  setIsBusy(false);
                  setKind('ok');
                  setStatus('Official FIR ready! Opening automatically...');
                  window.open(url, '_blank', 'noopener,noreferrer');
                } else if (tries >= 12) {
                  window.clearInterval(waitPages);
                  setIsBusy(false);
                  setKind('ok');
                  setStatus('Finished on GitHub Actions! Click again in a few seconds to open.');
                }
              }, 8000);
            } else {
              setIsBusy(false);
              setKind('err');
              setStatus(`Server fallback ended with: ${run.conclusion}. Try the direct SCRB redirect instead.`);
            }
          } else if (run) {
            setStatus(`Server fetch in progress (${run.status})... check #${attempts}`);
          }
        } catch {
          // ignore transient poll hiccup
        }
        if (attempts > 60) {
          window.clearInterval(timer);
          setIsBusy(false);
        }
      }, 7000);
    } catch (err: any) {
      setIsBusy(false);
      setKind('err');
      setStatus(err?.message || 'Could not start server fallback download.');
    }
  };

  const handleDownloadCSV = () => {
    const headers = ['FIR No', 'FIR Date', 'Incident Date', 'District', 'Police Station', 'Category', 'Sections', 'Complainant', 'Accused', 'Address', 'GPS'];
    const vals = [fir.firNo, fir.firDate, fir.incidentDate, fir.district, fir.policeStation, fir.category, fir.sections, fir.complainant, fir.accused, fir.address, fir.placeOfOccurrenceGR];
    const csv = headers.join(',') + '\n' + vals.map((v) => `"${String(v || '').replace(/"/g, '""')}"`).join(',');
    const blob = new Blob(['\uFEFF' + csv], { type: 'text/csv;charset=utf-8;' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `FIR_${String(fir.firNo).replace(/[^a-zA-Z0-9_-]/g, '_')}.csv`;
    a.click();
  };

  return (
    <div className="fixed inset-0 z-[100] bg-black/60 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="bg-white rounded-3xl shadow-2xl max-w-2xl w-full overflow-hidden border border-zinc-200">
        <div className="bg-zinc-900 text-white px-6 py-4 flex items-center justify-between">
          <div>
            <h3 className="text-base font-bold">FIR #{fir.firNo}</h3>
            <p className="text-xs text-zinc-400">
              {fir.policeStation} • {fir.district}
            </p>
          </div>
          <button
            onClick={onClose}
            className="text-zinc-400 hover:text-white p-1.5 rounded-lg transition-colors cursor-pointer"
          >
            <X size={18} />
          </button>
        </div>

        <div className="p-6 space-y-3 text-sm text-zinc-800">
          <div className="grid grid-cols-2 gap-3 bg-zinc-50 p-4 rounded-2xl border border-zinc-100">
            <div>
              <span className="text-[10px] font-bold text-zinc-400 uppercase block">FIR Date</span>
              {flexibleParseDate(fir.firDate) ? format(flexibleParseDate(fir.firDate)!, 'dd MMM yyyy, hh:mm a') : fir.firDate}
            </div>
            <div>
              <span className="text-[10px] font-bold text-zinc-400 uppercase block">Incident Date</span>
              {flexibleParseDate(fir.incidentDate) ? format(flexibleParseDate(fir.incidentDate)!, 'dd MMM yyyy, hh:mm a') : fir.incidentDate}
            </div>
            <div>
              <span className="text-[10px] font-bold text-zinc-400 uppercase block">Category</span>
              {fir.category}
            </div>
            <div>
              <span className="text-[10px] font-bold text-zinc-400 uppercase block">GPS (GR)</span>
              {fir.placeOfOccurrenceGR || `${fir.lat}, ${fir.lng}`}
            </div>
          </div>

          <div>
            <span className="text-[10px] font-bold text-zinc-400 uppercase block">Sections</span>
            <p className="font-mono text-xs bg-zinc-50 p-2.5 rounded-xl border border-zinc-100">{fir.sections}</p>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <span className="text-[10px] font-bold text-zinc-400 uppercase block">Complainant</span>
              <p className="text-xs">{fir.complainant || 'N/A'}</p>
            </div>
            <div>
              <span className="text-[10px] font-bold text-zinc-400 uppercase block">Accused</span>
              <p className="text-xs">{fir.accused || 'N/A'}</p>
            </div>
          </div>

          <div>
            <span className="text-[10px] font-bold text-zinc-400 uppercase block">Address</span>
            <p className="text-xs">{fir.address || 'N/A'}</p>
          </div>

          {/* 1-time Tampermonkey Auto-Fill Helper */}
          <div className="bg-amber-50 border border-amber-200 rounded-2xl p-3 text-[11px] text-amber-900 space-y-1">
            <div className="font-bold flex items-center gap-1.5">
              <Zap size={13} className="text-amber-600 shrink-0" />
              One-Time Browser Setup for Full SCRB Auto-Select &amp; Download
            </div>
            <p className="text-amber-800/90 leading-relaxed">
              Due to browser security (Same-Origin Policy), one website cannot click dropdowns inside{' '}
              <span className="font-mono">scrb.bihar.gov.in</span> directly. Install the tiny{' '}
              <a
                href="./downloads/scrb_auto_fir.user.js"
                target="_blank"
                rel="noopener noreferrer"
                className="underline font-bold text-amber-950 hover:text-amber-700"
              >
                SCRB Auto-FIR Userscript
              </a>{' '}
              once in Tampermonkey (Chrome/Edge) — after that, clicking the green button below opens SCRB, selects{' '}
              <strong>{fir.district}</strong> → <strong>{fir.policeStation}</strong>, searches{' '}
              <strong>{fir.firNo}</strong>, and downloads automatically.
            </p>
          </div>

          {status && (
            <div
              className={`flex items-center gap-2 text-xs px-3 py-2 rounded-xl border ${
                kind === 'ok'
                  ? 'bg-emerald-50 border-emerald-200 text-emerald-700'
                  : kind === 'err'
                  ? 'bg-rose-50 border-rose-200 text-rose-700'
                  : 'bg-indigo-50 border-indigo-200 text-indigo-700'
              }`}
            >
              {kind === 'running' && <RefreshCw size={13} className="animate-spin shrink-0" />}
              {kind === 'ok' && <CheckCircle2 size={13} className="shrink-0" />}
              {kind === 'err' && <AlertCircle size={13} className="shrink-0" />}
              <span>{status}</span>
            </div>
          )}
        </div>

        <div className="bg-zinc-50 px-6 py-4 flex flex-wrap items-center justify-end gap-2 border-t border-zinc-100">
          <button
            onClick={handleDirectSCRBRedirect}
            className="px-4 py-2 bg-emerald-600 hover:bg-emerald-700 text-white rounded-xl text-xs font-bold flex items-center gap-1.5 cursor-pointer shadow-sm"
          >
            <Zap size={14} />
            {cachedUrl ? 'Open Cached Official FIR' : 'Auto-Redirect & Download on SCRB'}
            {!cachedUrl && <ExternalLink size={12} />}
          </button>
          <button
            onClick={handleServerFallback}
            disabled={isBusy}
            title="Optional background fetch via GitHub Actions"
            className="px-3 py-2 bg-zinc-200 hover:bg-zinc-300 disabled:opacity-60 text-zinc-800 rounded-xl text-xs font-bold flex items-center gap-1.5 cursor-pointer"
          >
            {isBusy ? <RefreshCw size={13} className="animate-spin" /> : <Server size={13} />}
            Server Fallback
          </button>
          <button
            onClick={handleDownloadCSV}
            className="px-3.5 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded-xl text-xs font-bold flex items-center gap-1.5 cursor-pointer"
          >
            <Download size={14} /> CSV
          </button>
          <button
            onClick={() => window.print()}
            className="px-3.5 py-2 bg-zinc-900 hover:bg-zinc-800 text-white rounded-xl text-xs font-bold flex items-center gap-1.5 cursor-pointer"
          >
            <Printer size={14} /> Print / PDF
          </button>
        </div>
      </div>
    </div>
  );
}
