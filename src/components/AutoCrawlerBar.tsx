import React, { useEffect, useState } from 'react';
import { RefreshCw, KeyRound, MapPin, Database, CheckCircle2, AlertCircle } from 'lucide-react';
import { ALL_BIHAR_DISTRICTS } from '../constants';

interface CrawlMeta {
  district?: string;
  last_updated_utc?: string;
  total_known_keys?: number;
  new_added_last_run?: number;
  new_geocoded_last_run?: number;
  cached_locations?: number;
}

const GH_OWNER = 'sog14';
const GH_REPO = 'crime';
const GH_WORKFLOW = 'crawl_fir.yml';
const GH_BRANCH = 'main';
const TOKEN_KEY = 'sog14_crime_gh_token';

interface AutoCrawlerBarProps {
  onSyncComplete: () => void;
}

export function AutoCrawlerBar({ onSyncComplete }: AutoCrawlerBarProps) {
  const [meta, setMeta] = useState<CrawlMeta | null>(null);
  const [district, setDistrict] = useState<string>('Sitamarhi');
  const [isRunning, setIsRunning] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string>(
    'Daily auto-crawl runs at 07:00 AM IST via GitHub Actions.'
  );
  const [statusKind, setStatusKind] = useState<'idle' | 'running' | 'ok' | 'err'>('idle');

  const loadMeta = async () => {
    try {
      const res = await fetch(`./data/meta.json?t=${Date.now()}`);
      if (res.ok) {
        setMeta(await res.json());
      }
    } catch {
      // meta.json appears after first crawl
    }
  };

  useEffect(() => {
    loadMeta();
  }, []);

  const configureToken = () => {
    const existing = localStorage.getItem(TOKEN_KEY) || '';
    const entered = window.prompt(
      'Enter your GitHub Fine-Grained Token (Actions: Read & Write) for sog14/crime.\n' +
        'Stored ONLY in this browser (localStorage), never committed publicly:',
      existing
    );
    if (entered !== null) {
      localStorage.setItem(TOKEN_KEY, entered.trim());
      setStatusKind(entered.trim() ? 'ok' : 'idle');
      setStatusMsg(
        entered.trim()
          ? 'GitHub token saved locally. Click "Crawl / Update Now" to start.'
          : 'GitHub token cleared.'
      );
    }
  };

  const pollRunStatus = (token: string) => {
    let attempts = 0;
    const timer = window.setInterval(async () => {
      attempts += 1;
      try {
        const res = await fetch(
          `https://api.github.com/repos/${GH_OWNER}/${GH_REPO}/actions/workflows/${GH_WORKFLOW}/runs?per_page=1`,
          {
            headers: {
              Accept: 'application/vnd.github+json',
              Authorization: `Bearer ${token}`,
            },
          }
        );
        const data = await res.json();
        const run = data?.workflow_runs?.[0];
        if (!run) return;

        if (run.status === 'completed') {
          window.clearInterval(timer);
          setIsRunning(false);
          if (run.conclusion === 'success') {
            setStatusKind('ok');
            setStatusMsg('Crawl complete! Refreshing Supabase records and GPS hotspots...');
            onSyncComplete();
            window.setTimeout(loadMeta, 15000);
          } else {
            setStatusKind('err');
            setStatusMsg(`Crawl ended with status: ${run.conclusion}. Check GitHub Actions logs.`);
          }
        } else {
          setStatusMsg(`Crawler ${run.status} (${district}) — checking progress #${attempts}...`);
        }
      } catch {
        // transient network hiccup
      }
      if (attempts > 90) {
        window.clearInterval(timer);
        setIsRunning(false);
      }
    }, 10000);
  };

  const handleCrawlNow = async () => {
    let token = localStorage.getItem(TOKEN_KEY) || '';
    if (!token) {
      configureToken();
      token = localStorage.getItem(TOKEN_KEY) || '';
      if (!token) return;
    }

    setIsRunning(true);
    setStatusKind('running');
    setStatusMsg(`Starting live SCRB Bihar crawl for ${district}...`);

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
            inputs: { district, max_geocode: '80' },
          }),
        }
      );

      if (res.status !== 204) {
        const body = await res.text();
        throw new Error(`GitHub API ${res.status}: ${body.slice(0, 140)}`);
      }

      setStatusMsg(`Crawl queued for ${district}! Automatically polling until Supabase updates...`);
      pollRunStatus(token);
    } catch (err: any) {
      setIsRunning(false);
      setStatusKind('err');
      setStatusMsg(err?.message || 'Could not trigger GitHub Actions workflow.');
    }
  };

  return (
    <div className="bg-zinc-900 text-zinc-100 rounded-2xl p-4 shadow-md border border-zinc-800 flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-4 text-xs">
          <div className="flex items-center gap-1.5 text-zinc-300">
            <Database size={14} className="text-indigo-400" />
            <span>Last Crawl:</span>
            <strong className="text-white">{meta?.last_updated_utc || 'Pending first run'}</strong>
          </div>
          {meta && (
            <>
              <span className="px-2.5 py-0.5 rounded-full bg-zinc-800 text-emerald-400 font-semibold">
                +{meta.new_added_last_run ?? 0} new
              </span>
              <span className="flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-zinc-800 text-sky-400 font-semibold">
                <MapPin size={12} /> {meta.cached_locations ?? 0} GPS cached
              </span>
            </>
          )}
        </div>

        <div className="flex items-center gap-2">
          <select
            value={district}
            onChange={(e) => setDistrict(e.target.value)}
            disabled={isRunning}
            className="bg-zinc-800 border border-zinc-700 text-white text-xs rounded-lg px-2.5 py-2 focus:outline-none focus:ring-2 focus:ring-indigo-500"
          >
            {ALL_BIHAR_DISTRICTS.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </select>

          <button
            onClick={handleCrawlNow}
            disabled={isRunning}
            className="bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-xs font-bold px-3.5 py-2 rounded-lg flex items-center gap-2 transition-colors cursor-pointer"
          >
            <RefreshCw size={14} className={isRunning ? 'animate-spin' : ''} />
            {isRunning ? 'Crawling...' : 'Crawl / Update Now'}
          </button>

          <button
            onClick={configureToken}
            className="bg-zinc-800 hover:bg-zinc-700 text-zinc-200 text-xs font-semibold px-3 py-2 rounded-lg flex items-center gap-1.5 border border-zinc-700 transition-colors cursor-pointer"
            title="Configure GitHub Fine-Grained Token for the Crawl button"
          >
            <KeyRound size={13} /> Token
          </button>
        </div>
      </div>

      <div className="flex items-center gap-2 text-[11px] text-zinc-400">
        {statusKind === 'ok' && <CheckCircle2 size={13} className="text-emerald-400 shrink-0" />}
        {statusKind === 'err' && <AlertCircle size={13} className="text-rose-400 shrink-0" />}
        <span>{statusMsg}</span>
      </div>
    </div>
  );
}
