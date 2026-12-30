/**
 * Pure client-side helpers for VIMAS Bulk Camera Configuration Import:
 * - File extension format auto-detection
 * - In-place failed-entry extraction (YAML, JSON, CSV) so users can correct
 *   failed cameras without restarting the entire bulk configuration script
 * - Template download utility
 */

import type { BulkImportFormat } from './api';

export function detectFormatFromFilename(filename: string): BulkImportFormat {
  const lower = (filename || '').trim().toLowerCase();
  if (lower.endsWith('.yaml') || lower.endsWith('.yml')) return 'yaml';
  if (lower.endsWith('.json')) return 'json';
  if (lower.endsWith('.csv')) return 'csv';
  return 'auto';
}

/**
 * Split CSV content into logical records while honoring RFC 4180 quoted fields
 * (including embedded newlines inside quoted values).
 */
function splitCsvRecords(raw: string): string[] {
  const records: string[] = [];
  let current = '';
  let inQuotes = false;

  for (let i = 0; i < raw.length; i += 1) {
    const ch = raw[i];
    if (ch === '"') {
      current += ch;
      if (inQuotes && raw[i + 1] === '"') {
        current += '"';
        i += 1;
      } else {
        inQuotes = !inQuotes;
      }
      continue;
    }
    if (!inQuotes && (ch === '\n' || ch === '\r')) {
      if (ch === '\r' && raw[i + 1] === '\n') i += 1;
      if (current.trim().length > 0) {
        records.push(current);
      }
      current = '';
      continue;
    }
    current += ch;
  }
  if (current.trim().length > 0) {
    records.push(current);
  }
  return records;
}

/**
 * Extract only the failed camera entries (1-based indices) from a YAML, JSON,
 * or CSV script while preserving header rows / defaults blocks.
 *
 * Returns `{ script, extractedCount, supported }`. If the format cannot be
 * losslessly sliced (e.g., broken JSON/YAML syntax), returns the original
 * content with `supported: false` so the user never loses their work.
 */
export function extractFailedEntriesScript(
  content: string,
  formatDetected: string,
  failedIndices: number[],
): { script: string; extractedCount: number; supported: boolean } {
  const failedSet = new Set(
    failedIndices.filter((n) => Number.isInteger(n) && n >= 1),
  );
  if (failedSet.size === 0) {
    return { script: content, extractedCount: 0, supported: false };
  }

  const fmt = (formatDetected || '').toLowerCase();

  // 1. JSON
  if (fmt === 'json') {
    try {
      const parsed = JSON.parse(content) as unknown;
      if (Array.isArray(parsed)) {
        const filtered = parsed.filter((_, idx) => failedSet.has(idx + 1));
        return {
          script: JSON.stringify(filtered, null, 2),
          extractedCount: filtered.length,
          supported: true,
        };
      }
      if (parsed && typeof parsed === 'object') {
        const obj = parsed as Record<string, unknown>;
        if (Array.isArray(obj.cameras)) {
          const filtered = obj.cameras.filter((_, idx) => failedSet.has(idx + 1));
          return {
            script: JSON.stringify({ ...obj, cameras: filtered }, null, 2),
            extractedCount: filtered.length,
            supported: true,
          };
        }
      }
    } catch {
      return { script: content, extractedCount: 0, supported: false };
    }
  }

  // 2. CSV
  if (fmt === 'csv') {
    const records = splitCsvRecords(content);
    if (records.length >= 2) {
      const header = records[0];
      const rows = records.slice(1).filter((_, idx) => failedSet.has(idx + 1));
      return {
        script: [header, ...rows].join('\n') + '\n',
        extractedCount: rows.length,
        supported: true,
      };
    }
  }

  // 3. YAML — line-aware slicing of the `cameras:` sequence (or top-level sequence)
  if (fmt === 'yaml') {
    const lines = content.replace(/\r\n/g, '\n').split('\n');
    let camerasLineIdx = -1;
    let itemIndent: number | null = null;

    for (let i = 0; i < lines.length; i += 1) {
      const trimmed = lines[i].trim();
      if (/^cameras\s*:\s*$/.test(trimmed)) {
        camerasLineIdx = i;
        break;
      }
    }

    const startScan = camerasLineIdx >= 0 ? camerasLineIdx + 1 : 0;
    const prefixLines = camerasLineIdx >= 0 ? lines.slice(0, camerasLineIdx + 1) : [];
    const blocks: string[][] = [];
    const suffixLines: string[] = [];
    let currentBlock: string[] | null = null;
    let endedCamerasSection = false;

    for (let i = startScan; i < lines.length; i += 1) {
      const line = lines[i];
      const trimmed = line.trim();
      const indentMatch = line.match(/^(\s*)/);
      const indent = indentMatch ? indentMatch[1].length : 0;

      if (endedCamerasSection) {
        suffixLines.push(line);
        continue;
      }

      if (trimmed === '' || trimmed.startsWith('#')) {
        if (currentBlock) {
          currentBlock.push(line);
        } else if (camerasLineIdx < 0) {
          prefixLines.push(line);
        }
        continue;
      }

      const isSeqItem = /^-\s+/.test(trimmed) || trimmed === '-';
      if (itemIndent === null && isSeqItem) {
        itemIndent = indent;
      }

      if (itemIndent !== null && isSeqItem && indent === itemIndent) {
        if (currentBlock) blocks.push(currentBlock);
        currentBlock = [line];
        continue;
      }

      if (
        camerasLineIdx >= 0 &&
        indent === 0 &&
        !isSeqItem &&
        /^[A-Za-z_][A-Za-z0-9_]*\s*:/.test(trimmed)
      ) {
        if (currentBlock) {
          blocks.push(currentBlock);
          currentBlock = null;
        }
        endedCamerasSection = true;
        suffixLines.push(line);
        continue;
      }

      if (currentBlock) {
        currentBlock.push(line);
      } else {
        prefixLines.push(line);
      }
    }

    if (currentBlock) {
      blocks.push(currentBlock);
    }

    if (blocks.length > 0) {
      const kept = blocks.filter((_, idx) => failedSet.has(idx + 1));
      const outLines = [
        ...prefixLines,
        ...kept.flat(),
        ...suffixLines,
      ];
      return {
        script: `${outLines.join('\n').trimEnd()}\n`,
        extractedCount: kept.length,
        supported: true,
      };
    }
  }

  return { script: content, extractedCount: 0, supported: false };
}

export function triggerTextDownload(filename: string, content: string, mimeType = 'text/plain;charset=utf-8'): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
