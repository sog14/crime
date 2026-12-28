import React, { useState, useEffect, useRef } from 'react';
import {
  Download,
  RefreshCw,
  CheckCircle2,
  AlertCircle,
  Printer,
  X,
  ExternalLink,
  Copy,
  Check,
  CloudDownload,
} from 'lucide-react';
import { format } from 'date-fns';
import { FIRData } from '../types';
import { flexibleParseDate } from '../utils/crimeUtils';

const GH_OWNER = 'sog14';
const GH_REPO = 'crime';
const GH_WORKFLOW = 'download_fir.yml';
const GH_BRANCH = 'main';
const TOKEN_KEY = 'sog14_crime_gh_token';
const SCRB_BASE_URL = 'https://scrb.bihar.gov.in/FIRiew.aspx';

interface FIRDownloadModalProps {
  fir: FIRData;
  onClose: () => void;
}

export function FIRDownloadModal({ fir, onClose }: FIRDownloadModalProps) {
  const [status, setStatus] = useState<string>('');
  const [kind, setKind] = useState<'idle' | 'running' | 'ok' | 'err'>('idle');
  const [runUrl, setRunUrl] = useState<string>('');
  const [isBusy, setIsBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const pollRef = useRef<number | null>(null);

  const stopPolling = () => {
    if (pollRef.current !== null) {
      window.clearInterval(pollRef.current);
      pollRef.current = null;
    }
  };

  useEffect(() => {
    return () => stopPolling();
  }, []);

  const downloadRunArtifact = async (runId: number, token: string): Promise<boolean> => {
    const arRes = await fetch(
      `https://api.github.com/repos/${GH_OWNER}/${GH_REPO}/actions/runs/${runId}/artifacts`,
      {
        headers: {
          Accept: 'application/vnd.github+json',
          Authorization: `Bearer ${token}`,
        },
      }
    );
    if (!arRes.ok) throw new Error(`Artifacts API ${arRes.status}`);
    const arData = await arRes.json();
    const artifact = arData?.artifacts?.[0];
    if (!artifact?.archive_download_url) return false;

    const dlRes = await fetch(artifact.archive_download_url, {
      headers: {
        Accept: 'application/vnd.github+json',
        Authorization: `Bearer ${token}`,
      },
    });
    if (!dlRes.ok) throw new Error(`Download failed (${dlRes.status})`);

    const blob = await dlRes.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `FIR_${String(fir.firNo).replace(/[^a-zA-Z0-9_-]/g, '_')}.zip`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    return true;
  };

  const handleCloudAutoDownload = async () => {
    let token = localStorage.getItem(TOKEN_KEY) || '';
    if (!token) {
      const entered = window.prompt(
        'Enter your GitHub Fine-Grained Token (Actions: Read & Write) for sog14/crime.\n' +
          'Saved only in this browser:',
        ''
      );
      if (!entered || !entered.trim()) return;
      token = entered.trim();
      localStorage.setItem(TOKEN_KEY, token);
    }

    stopPolling();
    setIsBusy(true);
    setRunUrl('');
    setKind('running');
    setStatus(`Fetching FIR ${fir.firNo} (${fir.policeStation}, ${fir.district}) in the cloud (0 Git storage used)...`);

    const firYear = fir.year ? String(fir.year) : '';
    const dispatchTime = Date.now() - 5000;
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

      setStatus('Cloud fetch started (temporary artifact — auto-deletes in 24h). Waiting...');
      let attempts = 0;
      pollRef.current = window.setInterval(async () => {
        attempts += 1;
        try {
          const r = await fetch(
            `https://api.github.com/repos/${GH_OWNER}/${GH_REPO}/actions/workflows/${GH_WORKFLOW}/runs?per_page=3`,
            {
              headers: {
                Accept: 'application/vnd.github+json',
                Authorization: `Bearer ${token}`,
              },
            }
          );
          const data = await r.json();
          const runs = Array.isArray(data?.workflow_runs) ? data.workflow_runs : [];
          const run = runs.find((w: any) => new Date(w.created_at).getTime() >= dispatchTime) || runs[0];
          if (run?.html_url) setRunUrl(run.html_url);

          if (run && run.status === 'completed') {
            stopPolling();
            if (run.conclusion === 'success') {
              setStatus('FIR ready! Downloading temporary file directly to your device...');
              const ok = await downloadRunArtifact(run.id, token);
              setIsBusy(false);
              if (ok) {
                setKind('ok');
                setStatus('Downloaded! Temp cloud copy auto-deletes in 24h (0 GitHub repo storage used).');
              } else {
                setKind('err');
                setStatus('Run succeeded, but no FIR file was attached. Check "View log".');
              }
            } else {
              setIsBusy(false);
              setKind('err');
              setStatus(`Cloud fetch ended with: ${run.conclusion}. Tap "View log" to inspect.`);
            }
          } else if (run) {
            setStatus(`Cloud fetch in progress (${run.status})... check #${attempts}`);
          }
        } catch (pollErr: any) {
          if (attempts >= 3 && pollErr?.message?.includes('Download failed')) {
            stopPolling();
            setIsBusy(false);
            setKind('err');
            setStatus(pollErr.message);
          }
        }
        if (attempts >= 45) {
          stopPolling();
          setIsBusy(false);
          setKind('err');
          setStatus('Timed out waiting for GitHub Actions. Check "View log" below.');
        }
      }, 6000);
    } catch (err: any) {
      setIsBusy(false);
      setKind('err');
      setStatus(err?.message || 'Could not start cloud FIR download.');
    }
  };

  const handleCopyAndOpenSCRB = async () => {
    try {
      await navigator.clipboard.writeText(fir.firNo || '');
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    } catch {
      // clipboard blocked on older browser
    }
    window.open(SCRB_BASE_URL, '_blank', 'noopener,noreferrer');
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
      <div className="bg-white rounded-3xl shadow-2xl max-w-2xl w-full overflow-hidden border border-zinc-200 max-h-[92vh] flex flex-col">
        <div className="bg-zinc-900 text-white px-6 py-4 flex items-center justify-between shrink-0">
          <div>
            <h3 className="text-base font-bold">FIR #{fir.firNo}</h3>
            <p className="text-xs text-zinc-400">
              {fir.policeStation} • {fir.district}
            </p>
          </div>
          <button
            onClick={() => {
              stopPolling();
              onClose();
            }}
            className="text-zinc-400 hover:text-white p-1.5 rounded-lg transition-colors cursor-pointer"
          >
            <X size={18} />
          </button>
        </div>

        <div className="p-5 sm:p-6 space-y-3 text-sm text-zinc-800 overflow-y-auto">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 bg-zinc-50 p-4 rounded-2xl border border-zinc-100">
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
            <p className="font-mono text-xs bg-zinc-50 p-2.5 rounded-xl border border-zinc-100 break-words">{fir.sections}</p>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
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

          <p className="text-[11px] text-zinc-500 bg-zinc-50 border border-zinc-200 rounded-xl px-3 py-2">
            Zero GitHub storage bloat: cloud-fetched FIR files are saved as temporary 24-hour artifacts and streamed straight to your device — never committed to your repository.
          </p>

          {status && (
            <div
              className={`flex flex-wrap items-center justify-between gap-2 text-xs px-3 py-2.5 rounded-xl border ${
                kind === 'ok'
                  ? 'bg-emerald-50 border-emerald-200 text-emerald-700'
                  : kind === 'err'
                  ? 'bg-rose-50 border-rose-200 text-rose-700'
                  : 'bg-indigo-50 border-indigo-200 text-indigo-700'
              }`}
            >
              <div className="flex items-center gap-2 min-w-0">
                {kind === 'running' && <RefreshCw size={13} className="animate-spin shrink-0" />}
                {kind === 'ok' && <CheckCircle2 size={13} className="shrink-0" />}
                {kind === 'err' && <AlertCircle size={13} className="shrink-0" />}
                <span>{status}</span>
              </div>
              {runUrl && (
                <a
                  href={runUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="font-bold underline inline-flex items-center gap-1 shrink-0"
                >
                  View log <ExternalLink size={11} />
                </a>
              )}
            </div>
          )}
        </div>

        <div className="bg-zinc-50 px-5 py-4 flex flex-wrap items-center justify-end gap-2 border-t border-zinc-100 shrink-0">
          <button
            onClick={handleCloudAutoDownload}
            disabled={isBusy}
            className="px-4 py-2 bg-emerald-600 hover:bg-emerald-700 disabled:opacity-60 text-white rounded-xl text-xs font-bold flex items-center gap-1.5 cursor-pointer shadow-sm"
          >
            {isBusy ? <RefreshCw size={14} className="animate-spin" /> : <CloudDownload size={14} />}
            Auto-Fetch Official FIR (Cloud)
          </button>
          <button
            onClick={handleCopyAndOpenSCRB}
            className="px-3.5 py-2 bg-zinc-200 hover:bg-zinc-300 text-zinc-800 rounded-xl text-xs font-bold flex items-center gap-1.5 cursor-pointer"
          >
            {copied ? <Check size={13} /> : <Copy size={13} />}
            {copied ? 'Copied!' : 'Copy FIR & Open SCRB'}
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
