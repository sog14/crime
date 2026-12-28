import { isValid, parseISO, parse } from 'date-fns';
import { CrimeCategory } from "../types";

/**
 * Robustly parses a date string into a Date object.
 * Handles various formats common in Indian crime records.
 */
export function flexibleParseDate(dateStr: string): Date | null {
  if (!dateStr) return null;
  
  const s = String(dateStr).trim();
  if (!s) return null;

  // Try ISO first
  if (s.length >= 10 && s.includes('-')) {
    const date = parseISO(s);
    if (isValid(date)) return date;
  }

  // Try common formats
  const formats = [
    'yyyy-MM-dd HH:mm:ss',
    'dd-MM-yyyy HH:mm:ss',
    'dd/MM/yyyy HH:mm:ss',
    'yyyy-MM-dd',
    'dd-MM-yyyy',
    'dd/MM/yyyy',
    'dd.MM.yyyy'
  ];

  for (const fmt of formats) {
    try {
      const parsed = parse(s, fmt, new Date());
      if (isValid(parsed)) return parsed;
    } catch (e) {
      // Continue to next format
    }
  }

  // Last resort: native Date constructor
  const native = new Date(s);
  if (isValid(native)) return native;

  return null;
}

/**
 * Maps IPC, BNS, NDPS, and Arms Act sections to crime categories.
 */
export function categorizeCrime(sections: string, year?: number): CrimeCategory {
  const s = (sections || '').toLowerCase();
  const isBNS = s.includes('bns') || (year !== undefined && year >= 2025);
  const isIPC = s.includes('ipc') || (year !== undefined && year < 2024);

  // Organized Crime: BNS 111
  if (
    s.includes('organized crime') ||
    s.includes('organised crime') ||
    s.includes('crime syndicate') ||
    /\b111\s*\(\s*\d+\s*\)/.test(s) ||
    (isBNS && /\b111\b/.test(s)) ||
    /\bbns\s*[-/]?\s*111\b/.test(s)
  ) {
    return 'Organized Crime';
  }
  
  // 1. Murder: IPC 302, BNS 103
  if (s.includes('murder')) return 'Murder';
  
  if (isBNS && !s.includes('ipc')) {
    if (/\b103\b/.test(s)) return 'Murder';
  } else if (isIPC && !s.includes('bns')) {
    if (/\b302\b/.test(s)) return 'Murder';
  } else {
    if (year !== undefined && year >= 2025 && /\b302\b/.test(s)) {
      // Fall through to theft (BNS 302 = Snatching)
    } else if (/\b(103|302)\b/.test(s)) {
      return 'Murder';
    }
  }
  
  // 2. Culpable Homicide: IPC 304, BNS 105
  if (s.includes('homicide')) return 'Culpable Homicide';
  if (isBNS) {
    if (/\b105\b/.test(s)) return 'Culpable Homicide';
  } else {
    if (/\b304\b/.test(s)) return 'Culpable Homicide';
  }

  // 3. Dacoity: IPC 395, 396, BNS 310(2), 311
  if (s.includes('dacoity')) return 'Dacoity';
  if (isBNS) {
    if (/\b311\b/.test(s) || s.includes('310(2)')) return 'Dacoity';
  } else {
    if (/\b(395|396)\b/.test(s)) return 'Dacoity';
  }
  
  // 4. Robbery / Loot: IPC 392, 394, BNS 309, 310
  if (s.includes('robbery') || s.includes('loot')) return 'Robbery';
  if (isBNS) {
    if (/\b(309|310)\b/.test(s)) return 'Robbery';
  } else {
    if (/\b(392|394)\b/.test(s)) return 'Robbery';
  }
  
  // 5. Extortion: IPC 384, BNS 308
  if (s.includes('extortion')) return 'Extortion';
  if (isBNS) {
    if (/\b308\b/.test(s)) return 'Extortion';
  } else {
    if (/\b384\b/.test(s)) return 'Extortion';
  }

  // 6. Kidnapping for Ransom: IPC 364A, BNS 140
  if (s.includes('ransom') || s.includes('kidnap')) return 'Ransom';
  if (isBNS) {
    if (/\b140\b/.test(s)) return 'Ransom';
  } else {
    if (/\b364a\b/.test(s)) return 'Ransom';
  }

  // 7. NDPS Act
  if (
    /\bn\.?\s*d\.?\s*p\.?\s*s\.?\b/.test(s) ||
    s.includes('narcotic') ||
    s.includes('psychotropic') ||
    /\b(?:8\s*\(\s*c\s*\)|20\s*\(\s*b\s*\)|21\s*\(\s*[abc]\s*\)|22\s*\(\s*[abc]\s*\))\b/.test(s)
  ) {
    return 'NDPS';
  }

  // 8. Arms Act
  if (
    /\barms\s*act\b/.test(s) ||
    /\b25\s*\(\s*1\s*[-–]?\s*[a-cb]\s*\)/.test(s) ||
    /\b(?:25|26|27|35)\s*(?:of\s*)?arms\b/.test(s)
  ) {
    return 'Arms Act';
  }
  
  // 9. Theft: IPC 379, BNS 303 (and BNS 302 snatching)
  if (s.includes('theft')) return 'Theft';
  if (isBNS) {
    if (/\b303\b/.test(s)) return 'Theft';
    if (/\b302\b/.test(s)) return 'Theft';
  } else {
    if (/\b379\b/.test(s)) return 'Theft';
  }

  // Assault fallback
  if (/\b(323|324|354|115|74)\b/i.test(s) || s.includes('assault')) {
    return 'Assault';
  }

  // Fraud fallback
  if (/\b(420|318)\b/i.test(s) || s.includes('fraud') || s.includes('cheating')) {
    return 'Fraud';
  }

  return 'Other';
}
