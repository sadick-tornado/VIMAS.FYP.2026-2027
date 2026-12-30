/**
 * Seamless Aspect-Ratio Video Wall Packing Engine.
 *
 * Shared by both the Multi-Video Analysis Wall and the Live Multi-Camera Wall.
 *
 * Mathematical guarantees:
 * 1. Zero aspect-ratio distortion: every placed tile has widthPx / heightPx == exact resolved aspectRatio.
 * 2. Zero black bars & zero cropping: video/img elements render at 100% x 100% matching their native proportions.
 * 3. Seamless edge-to-edge rows in View Mode (gapPx = 0): adjacent videos touch flush with zero borders,
 *    margins, or wasted gaps, even when mixing portrait (9:16), square (1:1), 4:3, and landscape (16:9) feeds.
 * 4. Optimal Dynamic Programming (Knuth-Plass) row partitioning prevents ugly oversized orphan rows.
 * 5. Safe height clamping ensures a single tall portrait video or narrow viewport never overflows vertically.
 */

export type MediaOrientation = 'landscape' | 'portrait' | 'square';

export interface SeamlessMediaInput {
  id: string;
  width?: number | null;
  height?: number | null;
  aspectRatio?: number | null;
  /** Optional relative emphasis weight (e.g., colSpan >= 2 on Live Camera Wall). Defaults to 1. */
  emphasis?: number;
}

export interface SeamlessPlacedTile {
  id: string;
  aspectRatio: number;
  orientation: MediaOrientation;
  /** Exact pixel width inside the row (guaranteed <= containerWidth). */
  widthPx: number;
  /** Exact pixel height shared by every tile in the row. */
  heightPx: number;
  /** Percentage of the row's content width (sum across a justified row == 100%). */
  widthPct: number;
  /** CSS flex-grow proportional to aspectRatio so browser resizing stays flush between ResizeObserver ticks. */
  flexGrow: number;
}

export interface SeamlessWallRow {
  rowIndex: number;
  heightPx: number;
  /** Total pixel width of tiles + gaps in this row (equals containerWidth when justified). */
  rowWidthPx: number;
  /** True when the row spans 100% of containerWidth flush edge-to-edge. */
  justified: boolean;
  tiles: SeamlessPlacedTile[];
}

export interface SeamlessWallLayoutResult {
  containerWidth: number;
  totalHeightPx: number;
  rows: SeamlessWallRow[];
  orientationCounts: {
    landscape: number;
    portrait: number;
    square: number;
  };
}

export interface SeamlessWallOptions {
  /** Desired visual density (e.g. 1, 2, 4, 6, 9, or custom count). */
  desiredTiles?: number;
  /** Target columns hint from preset (1..4). */
  preferredColumns?: number;
  /** Available viewport height budget for the wall (defaults to 760px). */
  availableHeight?: number;
  /** Gap between tiles in pixels (0 in frameless View Mode, e.g. 10 in Edit Mode). */
  gapPx?: number;
  /** Minimum comfortable row height in pixels. */
  minRowHeight?: number;
  /** Maximum row height in pixels (prevents portrait videos from blowing up vertically). */
  maxRowHeight?: number;
}

export const DEFAULT_ASPECT_RATIO = 16 / 9;
export const MIN_SAFE_ASPECT_RATIO = 0.42; // ~9:21 ultra-tall portrait safety clamp
export const MAX_SAFE_ASPECT_RATIO = 2.6; // ~21:8 ultra-wide safety clamp

export function classifyOrientation(aspectRatio: number): MediaOrientation {
  if (aspectRatio < 0.92) return 'portrait';
  if (aspectRatio > 1.08) return 'landscape';
  return 'square';
}

export function resolveSafeAspectRatio(
  width?: number | null,
  height?: number | null,
  explicitAspectRatio?: number | null,
  fallback = DEFAULT_ASPECT_RATIO,
): number {
  let raw: number | null = null;
  if (
    typeof width === 'number' &&
    typeof height === 'number' &&
    Number.isFinite(width) &&
    Number.isFinite(height) &&
    width > 0 &&
    height > 0
  ) {
    raw = width / height;
  } else if (
    typeof explicitAspectRatio === 'number' &&
    Number.isFinite(explicitAspectRatio) &&
    explicitAspectRatio > 0
  ) {
    raw = explicitAspectRatio;
  }

  if (raw === null) return fallback;
  return Math.max(MIN_SAFE_ASPECT_RATIO, Math.min(MAX_SAFE_ASPECT_RATIO, raw));
}

/**
 * Helper to avoid React state thrashing when media metadata reports identical dimensions.
 */
export function aspectRatioChangedSignificantly(
  previous: number | undefined,
  next: number,
  epsilon = 0.015,
): boolean {
  if (previous === undefined || !Number.isFinite(previous)) return true;
  return Math.abs(previous - next) > epsilon;
}

/**
 * Compute optimal seamless justified rows for a list of videos/streams with arbitrary aspect ratios.
 *
 * Uses exact Dynamic Programming over row breaks so mixed portrait (9:16) and landscape (16:9)
 * videos pack cleanly edge-to-edge with zero distortion, zero black bars, and balanced row heights.
 */
export function computeSeamlessWallRows(
  items: SeamlessMediaInput[],
  containerWidthInput: number,
  options: SeamlessWallOptions = {},
): SeamlessWallLayoutResult {
  const containerWidth = Math.max(240, Math.floor(Number(containerWidthInput) || 1000));
  const gapPx = Math.max(0, Math.round(options.gapPx ?? 0));
  const availableHeight = Math.max(320, Math.floor(options.availableHeight ?? 760));

  const orientationCounts = { landscape: 0, portrait: 0, square: 0 };
  if (items.length === 0) {
    return {
      containerWidth,
      totalHeightPx: 0,
      rows: [],
      orientationCounts,
    };
  }

  const normalized = items.map((item) => {
    const ar = resolveSafeAspectRatio(item.width, item.height, item.aspectRatio);
    const orientation = classifyOrientation(ar);
    orientationCounts[orientation] += 1;
    const emphasis =
      typeof item.emphasis === 'number' && Number.isFinite(item.emphasis) && item.emphasis > 0
        ? Math.min(2.5, Math.max(0.75, item.emphasis))
        : 1;
    return { id: item.id, aspectRatio: ar, orientation, emphasis };
  });

  const n = normalized.length;

  // Special case: Single video — fit cleanly within containerWidth x availableHeight at exact aspect ratio
  if (n === 1) {
    const only = normalized[0];
    const maxSingleH = Math.max(260, Math.min(options.maxRowHeight ?? availableHeight, availableHeight));
    const widthDrivenH = containerWidth / only.aspectRatio;
    const heightPx = Math.min(widthDrivenH, maxSingleH);
    const widthPx = Math.min(containerWidth, heightPx * only.aspectRatio);
    const justified = Math.abs(widthPx - containerWidth) <= 1.5;
    return {
      containerWidth,
      totalHeightPx: Math.round(heightPx),
      orientationCounts,
      rows: [
        {
          rowIndex: 0,
          heightPx,
          rowWidthPx: widthPx,
          justified,
          tiles: [
            {
              id: only.id,
              aspectRatio: only.aspectRatio,
              orientation: only.orientation,
              widthPx,
              heightPx,
              widthPct: 100,
              flexGrow: only.aspectRatio,
            },
          ],
        },
      ],
    };
  }

  // Choose ideal row count & target row height based on total aspect-ratio sum and viewport budget
  const totalAspectSum = normalized.reduce((acc, it) => acc + it.aspectRatio, 0);
  const preferredCols = options.preferredColumns ?? Math.min(4, Math.ceil(Math.sqrt(n)));

  // Estimate natural row count so the wall fits comfortably inside availableHeight without cramping
  const minRowHeight = Math.max(
    110,
    options.minRowHeight ?? (containerWidth < 600 ? 150 : n >= 9 ? 175 : 210),
  );
  const maxRowHeight = Math.max(
    minRowHeight + 80,
    options.maxRowHeight ??
      Math.min(
        Math.round(availableHeight * (n <= 3 ? 0.88 : 0.68)),
        containerWidth < 600 ? 480 : 540,
      ),
  );

  // Target row height that lets the entire wall fit nicely around availableHeight
  // Formula: totalArea ~= W * totalHeight, and each row height h_r ~= W / sum(r_in_row),
  // so sum(h_r) ~= (W * R^2) / totalAspectSum -> ideal R ~= sqrt(availableHeight * totalAspectSum / W)
  const idealRowsFromBudget = Math.max(
    1,
    Math.min(
      n,
      Math.round(Math.sqrt((availableHeight * totalAspectSum) / containerWidth)),
    ),
  );
  // Also respect dense layouts when container is narrow
  const mobileMinRows = containerWidth < 560 ? Math.ceil(n / 2) : 1;
  const targetRows = Math.max(mobileMinRows, idealRowsFromBudget);
  const targetRowHeight = Math.max(
    minRowHeight,
    Math.min(
      maxRowHeight,
      Math.round(availableHeight / Math.max(1, targetRows)),
    ),
  );

  // Prefix sums of aspect ratios for O(1) row height queries
  const prefixRatio = new Array<number>(n + 1).fill(0);
  for (let i = 0; i < n; i += 1) {
    prefixRatio[i + 1] = prefixRatio[i] + normalized[i].aspectRatio;
  }

  // Maximum items allowed per row so individual tiles never become unreadable slivers
  const maxItemsPerRow = Math.max(
    2,
    Math.min(
      n,
      containerWidth < 560 ? 3 : Math.max(preferredCols + 2, 6),
    ),
  );

  // Dynamic Programming: dp[i] = minimum total badness to lay out items [0..i-1]
  const dp = new Array<number>(n + 1).fill(Number.POSITIVE_INFINITY);
  const prevBreak = new Array<number>(n + 1).fill(0);
  dp[0] = 0;

  for (let end = 1; end <= n; end += 1) {
    const startMin = Math.max(0, end - maxItemsPerRow);
    for (let start = startMin; start < end; start += 1) {
      const count = end - start;
      const sumR = prefixRatio[end] - prefixRatio[start];
      const usableW = Math.max(60, containerWidth - (count - 1) * gapPx);
      const rawH = usableW / sumR;

      // Penalize log deviation from targetRowHeight (symmetric for taller vs shorter rows)
      const logDev = Math.log(rawH / targetRowHeight);
      let cost = logDev * logDev * 10;

      // Strong penalty for overflowing maxRowHeight or crushing below minRowHeight
      if (rawH > maxRowHeight) {
        const excessRatio = (rawH - maxRowHeight) / maxRowHeight;
        cost += 14 + excessRatio * excessRatio * 45;
      } else if (rawH < minRowHeight) {
        const deficitRatio = (minRowHeight - rawH) / minRowHeight;
        cost += 12 + deficitRatio * deficitRatio * 40;
      }

      // Check individual tile minimum width (prevent narrow vertical slivers on small widths)
      let minTileW = Number.POSITIVE_INFINITY;
      for (let k = start; k < end; k += 1) {
        const tw = rawH * normalized[k].aspectRatio;
        if (tw < minTileW) minTileW = tw;
      }
      const minComfortableWidth = containerWidth < 600 ? 96 : 128;
      if (minTileW < minComfortableWidth) {
        const wDeficit = (minComfortableWidth - minTileW) / minComfortableWidth;
        cost += 15 + wDeficit * wDeficit * 45;
      }

      // Discourage lonely 1-tile orphan rows when n >= 2 unless it's a wide/emphasized tile
      if (count === 1 && n >= 2) {
        const single = normalized[start];
        const isEmphasized = single.emphasis >= 1.5;
        if (!isEmphasized) {
          cost += single.orientation === 'portrait' ? 35 : 8;
        }
      }

      const totalCost = dp[start] + cost;
      if (totalCost < dp[end]) {
        dp[end] = totalCost;
        prevBreak[end] = start;
      }
    }
  }

  // Reconstruct optimal row slices
  const slices: Array<[number, number]> = [];
  let cursor = n;
  while (cursor > 0) {
    const start = prevBreak[cursor];
    slices.push([start, cursor]);
    cursor = start;
  }
  slices.reverse();

  // Convert slices into exact pixel/percentage tile coordinates
  const rows: SeamlessWallRow[] = [];
  let totalHeightPx = 0;

  slices.forEach(([start, end], rowIndex) => {
    const slice = normalized.slice(start, end);
    const count = slice.length;
    const sumR = slice.reduce((acc, it) => acc + it.aspectRatio, 0);
    const usableW = Math.max(60, containerWidth - (count - 1) * gapPx);
    const rawH = usableW / sumR;

    // Guard against extreme vertical blowup (e.g., 1 lonely portrait video on a narrow layout)
    const hardMaxH = Math.max(maxRowHeight * 1.18, availableHeight * 0.9);
    const clampedH = Math.min(rawH, hardMaxH);
    const justified = Math.abs(clampedH - rawH) < 0.5;
    const actualContentW = clampedH * sumR;
    const rowWidthPx = actualContentW + (count - 1) * gapPx;

    const tiles: SeamlessPlacedTile[] = slice.map((it) => {
      const widthPx = clampedH * it.aspectRatio;
      const widthPct = (it.aspectRatio / sumR) * 100;
      return {
        id: it.id,
        aspectRatio: it.aspectRatio,
        orientation: it.orientation,
        widthPx,
        heightPx: clampedH,
        widthPct,
        flexGrow: it.aspectRatio,
      };
    });

    rows.push({
      rowIndex,
      heightPx: clampedH,
      rowWidthPx: Math.min(containerWidth, rowWidthPx),
      justified,
      tiles,
    });
    totalHeightPx += clampedH + (rowIndex > 0 ? gapPx : 0);
  });

  return {
    containerWidth,
    totalHeightPx: Math.round(totalHeightPx),
    rows,
    orientationCounts,
  };
}

/* -------------------------------------------------------------------------- */
/* Full-Screen 100%-Coverage Zero-Black-Space Mosaic Layout Engine            */
/* -------------------------------------------------------------------------- */

export interface FullscreenMosaicTile {
  id: string;
  aspectRatio: number;
  orientation: MediaOrientation;
  xPx: number;
  yPx: number;
  widthPx: number;
  heightPx: number;
  leftPct: number;
  topPct: number;
  widthPct: number;
  heightPct: number;
  /** Ratio distortion factor >= 1.0 (1.0 = exact native aspect ratio match). */
  aspectDistortion: number;
}

export interface FullscreenMosaicResult {
  viewportWidth: number;
  viewportHeight: number;
  tiles: FullscreenMosaicTile[];
  maxAspectDistortion: number;
  coverageRatio: number;
}

interface NormalizedFsItem {
  id: string;
  aspectRatio: number;
  orientation: MediaOrientation;
}

/**
 * Partition `items` into `rowCount` contiguous rows filling an exact box `(ox, oy, W, H)`
 * with zero gaps and exact 100% area coverage, minimizing aspect ratio distortion.
 */
function solveExactBoxRowPartition(
  items: NormalizedFsItem[],
  ox: number,
  oy: number,
  boxW: number,
  boxH: number,
): { tiles: FullscreenMosaicTile[]; cost: number; maxDistortion: number; naturalHeightPerWidth: number } {
  const n = items.length;
  const maxRows = Math.min(n, 5);
  const prefixR = new Array<number>(n + 1).fill(0);
  for (let i = 0; i < n; i += 1) {
    prefixR[i + 1] = prefixR[i] + items[i].aspectRatio;
  }

  let bestCost = Number.POSITIVE_INFINITY;
  let bestSlices: Array<[number, number]> = [[0, n]];
  let bestSigma = 1 / Math.max(0.01, prefixR[n]);

  // Evaluate exact DP for every feasible row count R = 1..maxRows
  // For a fixed R, every tile in a row partition shares scale factor lambda = (boxW * Sigma) / boxH,
  // where Sigma = sum(1 / S_r). So minimizing |ln(boxW * Sigma / boxH)| is equivalent to finding
  // Sigma as close as possible to targetSigma = boxH / boxW!
  const targetSigma = boxH / Math.max(1, boxW);

  // Recursively enumerate valid balanced partitions for n <= 16 (ultra-fast with branch pruning)
  const currentSlices: Array<[number, number]> = [];
  const search = (start: number, rowsLeft: number, accSigma: number) => {
    if (rowsLeft === 1) {
      const sumR = prefixR[n] - prefixR[start];
      const totalSigma = accSigma + 1 / sumR;
      const ratio = totalSigma / targetSigma;
      const logErr = Math.abs(Math.log(ratio));
      // Add tiny regularizer preferring balanced row heights and avoiding tiny slivers
      let minRowFrac = 1;
      let minTileW = boxW;
      for (let idx = 0; idx < currentSlices.length; idx += 1) {
        const [a, b] = currentSlices[idx];
        const sr = prefixR[b] - prefixR[a];
        const rowFrac = (1 / sr) / totalSigma;
        if (rowFrac < minRowFrac) minRowFrac = rowFrac;
        for (let k = a; k < b; k += 1) {
          const tw = (items[k].aspectRatio / sr) * boxW;
          if (tw < minTileW) minTileW = tw;
        }
      }
      const lastRowFrac = (1 / sumR) / totalSigma;
      if (lastRowFrac < minRowFrac) minRowFrac = lastRowFrac;
      for (let k = start; k < n; k += 1) {
        const tw = (items[k].aspectRatio / sumR) * boxW;
        if (tw < minTileW) minTileW = tw;
      }

      const rowHMin = minRowFrac * boxH;
      let cost = logErr * 10;
      if (minTileW < 96) cost += ((96 - minTileW) / 96) * 8;
      if (rowHMin < 88) cost += ((88 - rowHMin) / 88) * 8;
      // Mild tie-breaker: prefer evenly balanced row counts when distortions are near-equal
      cost += (rowsLeft === 1 ? 0 : 0.001) + Math.abs(totalSigma - targetSigma) * 0.02;

      if (cost < bestCost) {
        bestCost = cost;
        bestSigma = totalSigma;
        bestSlices = [...currentSlices, [start, n]];
      }
      return;
    }

    const remaining = n - start;
    const maxEnd = n - (rowsLeft - 1);
    // Keep row counts reasonably balanced when n is large to keep search instant (<1ms)
    const minTake = remaining >= 10 ? Math.max(1, Math.floor(remaining / rowsLeft) - 2) : 1;
    const maxTake = remaining >= 10 ? Math.min(maxEnd - start, Math.ceil(remaining / rowsLeft) + 2) : maxEnd - start;

    for (let take = minTake; take <= maxTake; take += 1) {
      const end = start + take;
      const sumR = prefixR[end] - prefixR[start];
      const nextSigma = accSigma + 1 / sumR;
      // Prune if already wildly past targetSigma
      if (nextSigma > targetSigma * 3.8 && bestCost < 8) continue;
      currentSlices.push([start, end]);
      search(end, rowsLeft - 1, nextSigma);
      currentSlices.pop();
    }
  };

  for (let r = 1; r <= maxRows; r += 1) {
    search(0, r, 0);
  }

  // Convert winning row slices into exact non-overlapping rectangles covering 100% of boxW x boxH
  const tiles: FullscreenMosaicTile[] = [];
  let yCursor = oy;
  let maxDistortion = 1;

  bestSlices.forEach(([start, end], rowIdx) => {
    const isLastRow = rowIdx === bestSlices.length - 1;
    const sumR = prefixR[end] - prefixR[start];
    const rowH = isLastRow
      ? Math.max(1, oy + boxH - yCursor)
      : Math.max(1, boxH * ((1 / sumR) / bestSigma));

    let xCursor = ox;
    for (let k = start; k < end; k += 1) {
      const isLastCol = k === end - 1;
      const it = items[k];
      const tileW = isLastCol
        ? Math.max(1, ox + boxW - xCursor)
        : Math.max(1, boxW * (it.aspectRatio / sumR));
      const boxRatio = tileW / rowH;
      const distortion = Math.max(boxRatio / it.aspectRatio, it.aspectRatio / boxRatio);
      if (distortion > maxDistortion) maxDistortion = distortion;

      tiles.push({
        id: it.id,
        aspectRatio: it.aspectRatio,
        orientation: it.orientation,
        xPx: xCursor,
        yPx: yCursor,
        widthPx: tileW,
        heightPx: rowH,
        leftPct: 0,
        topPct: 0,
        widthPct: 0,
        heightPct: 0,
        aspectDistortion: distortion,
      });
      xCursor += tileW;
    }
    yCursor += rowH;
  });

  return { tiles, cost: bestCost, maxDistortion, naturalHeightPerWidth: bestSigma };
}

/**
 * Compute an exact 100%-coverage zero-black-space mosaic for Full-Screen Wall Mode (`100vw x 100vh`).
 *
 * Evaluates:
 * 1. Exact Multi-Row Partition covering 100% of W x H.
 * 2. Optimal 2-Column Split (Left Column + Right Column) where column widths are solved analytically
 *    so portrait columns and landscape stacks harmonize with minimal aspect distortion.
 * 3. Orientation-Grouped 2-Column Split when mixed portrait + landscape feeds are present.
 *
 * Guarantees:
 * - Zero black space: union of tiles == exact [0, W] x [0, H] (coverageRatio == 1.0).
 * - Zero overlap and zero overflow.
 * - Deterministic placement: toggling Analyzed <-> Original keeps every video in the exact same box.
 */
export function computeFullscreenCoverageLayout(
  items: SeamlessMediaInput[],
  viewportWidthInput: number,
  viewportHeightInput: number,
): FullscreenMosaicResult {
  const W = Math.max(240, Math.floor(Number(viewportWidthInput) || 1280));
  const H = Math.max(200, Math.floor(Number(viewportHeightInput) || 720));

  if (items.length === 0) {
    return {
      viewportWidth: W,
      viewportHeight: H,
      tiles: [],
      maxAspectDistortion: 1,
      coverageRatio: 0,
    };
  }

  const normalized: NormalizedFsItem[] = items.map((item) => {
    const ar = resolveSafeAspectRatio(item.width, item.height, item.aspectRatio);
    return {
      id: item.id,
      aspectRatio: ar,
      orientation: classifyOrientation(ar),
    };
  });

  // Candidate 1: Single full-screen optimal multi-row partition
  let best = solveExactBoxRowPartition(normalized, 0, 0, W, H);

  // Helper to evaluate 2-column vertical split (Left = leftItems, Right = rightItems)
  const tryTwoColumnSplit = (leftItems: NormalizedFsItem[], rightItems: NormalizedFsItem[]) => {
    if (leftItems.length === 0 || rightItems.length === 0) return;
    // Estimate natural width proportions from aspect sums and also try analytic ratio splits
    const sumL = leftItems.reduce((a, x) => a + x.aspectRatio, 0);
    const sumR = rightItems.reduce((a, x) => a + x.aspectRatio, 0);
    const baseFrac = sumL / Math.max(0.01, sumL + sumR);
    const candidateFracs = Array.from(
      new Set([
        Math.min(0.8, Math.max(0.2, baseFrac)),
        Math.min(0.8, Math.max(0.2, leftItems.length / normalized.length)),
        0.33,
        0.5,
        0.67,
      ]),
    );

    for (const frac of candidateFracs) {
      const wL = Math.max(120, Math.round(W * frac));
      const wR = W - wL;
      if (wR < 120) continue;

      const solL = solveExactBoxRowPartition(leftItems, 0, 0, wL, H);
      const solR = solveExactBoxRowPartition(rightItems, wL, 0, wR, H);

      // Refine exact analytic column width using the actual winning Sigma_L & Sigma_R
      const exactWL = Math.round(
        W * (solR.naturalHeightPerWidth / (solL.naturalHeightPerWidth + solR.naturalHeightPerWidth)),
      );
      const clampedWL = Math.max(120, Math.min(W - 120, exactWL));
      const finalL =
        Math.abs(clampedWL - wL) > 8
          ? solveExactBoxRowPartition(leftItems, 0, 0, clampedWL, H)
          : solL;
      const finalR =
        Math.abs(clampedWL - wL) > 8
          ? solveExactBoxRowPartition(rightItems, clampedWL, 0, W - clampedWL, H)
          : solR;

      const maxD = Math.max(finalL.maxDistortion, finalR.maxDistortion);
      const combinedCost =
        Math.log(maxD) * 10 +
        ((finalL.cost * leftItems.length + finalR.cost * rightItems.length) / normalized.length) * 0.5;

      const bestScore = Math.log(best.maxDistortion) * 10 + best.cost * 0.5;
      if (combinedCost + 0.15 < bestScore) {
        best = {
          tiles: [...finalL.tiles, ...finalR.tiles],
          cost: (finalL.cost * leftItems.length + finalR.cost * rightItems.length) / normalized.length,
          maxDistortion: maxD,
          naturalHeightPerWidth: H / W,
        };
      }
    }
  };

  // Candidate 2: 2-Column split in natural slot order (for N = 2..12)
  if (normalized.length >= 2 && normalized.length <= 12) {
    for (let split = 1; split < normalized.length; split += 1) {
      tryTwoColumnSplit(normalized.slice(0, split), normalized.slice(split));
    }
  }

  // Candidate 3: Orientation-grouped 2-Column split (portrait group vs landscape/square group)
  const portraits = normalized.filter((x) => x.orientation === 'portrait');
  const nonPortraits = normalized.filter((x) => x.orientation !== 'portrait');
  if (portraits.length > 0 && nonPortraits.length > 0) {
    tryTwoColumnSplit(nonPortraits, portraits);
    tryTwoColumnSplit(portraits, nonPortraits);
  }

  // Fill exact percentage coordinates for responsive subpixel-clean rendering
  const finalizedTiles: FullscreenMosaicTile[] = best.tiles.map((t) => ({
    ...t,
    leftPct: (t.xPx / W) * 100,
    topPct: (t.yPx / H) * 100,
    widthPct: (t.widthPx / W) * 100,
    heightPct: (t.heightPx / H) * 100,
  }));

  const coveredArea = finalizedTiles.reduce((acc, t) => acc + t.widthPx * t.heightPx, 0);

  return {
    viewportWidth: W,
    viewportHeight: H,
    tiles: finalizedTiles,
    maxAspectDistortion: best.maxDistortion,
    coverageRatio: coveredArea / (W * H),
  };
}

/**
 * Solve an exact UNCROPPED multi-row layout for `items` normalized to unit height = 1.0:
 * Every tile keeps its exact native aspect ratio (0% zoom, 0% crop, 0% distortion).
 * Returns relative tile boxes inside `[0, blockWidth] x [0, 1]`, where `blockWidth = 1 / Sigma`.
 */
function solveExactUncroppedBlock(
  items: NormalizedFsItem[],
  targetWidthPerHeight: number,
): {
  widthPerHeight: number;
  tiles: Array<{
    id: string;
    aspectRatio: number;
    orientation: MediaOrientation;
    x: number;
    y: number;
    w: number;
    h: number;
  }>;
} {
  const n = items.length;
  const maxRows = Math.min(n, 5);
  const prefixR = new Array<number>(n + 1).fill(0);
  for (let i = 0; i < n; i += 1) {
    prefixR[i + 1] = prefixR[i] + items[i].aspectRatio;
  }

  const targetSigma = 1 / Math.max(0.1, targetWidthPerHeight);
  let bestScore = Number.POSITIVE_INFINITY;
  let bestSlices: Array<[number, number]> = [[0, n]];
  let bestSigma = 1 / Math.max(0.01, prefixR[n]);

  const currentSlices: Array<[number, number]> = [];
  const search = (start: number, rowsLeft: number, accSigma: number) => {
    if (rowsLeft === 1) {
      const sumR = prefixR[n] - prefixR[start];
      const totalSigma = accSigma + 1 / sumR;
      const err = Math.abs(Math.log(totalSigma / targetSigma));
      // Mild preference against overly tiny rows when scores tie
      let minFrac = (1 / sumR) / totalSigma;
      for (const [a, b] of currentSlices) {
        const f = (1 / (prefixR[b] - prefixR[a])) / totalSigma;
        if (f < minFrac) minFrac = f;
      }
      const score = err + (minFrac < 0.14 ? (0.14 - minFrac) * 2 : 0);
      if (score < bestScore) {
        bestScore = score;
        bestSigma = totalSigma;
        bestSlices = [...currentSlices, [start, n]];
      }
      return;
    }

    const remaining = n - start;
    const maxEnd = n - (rowsLeft - 1);
    const minTake = remaining >= 10 ? Math.max(1, Math.floor(remaining / rowsLeft) - 2) : 1;
    const maxTake = remaining >= 10 ? Math.min(maxEnd - start, Math.ceil(remaining / rowsLeft) + 2) : maxEnd - start;

    for (let take = minTake; take <= maxTake; take += 1) {
      const end = start + take;
      const sumR = prefixR[end] - prefixR[start];
      const nextSigma = accSigma + 1 / sumR;
      if (nextSigma > targetSigma * 4.5 && bestScore < 0.8) continue;
      currentSlices.push([start, end]);
      search(end, rowsLeft - 1, nextSigma);
      currentSlices.pop();
    }
  };

  for (let r = 1; r <= maxRows; r += 1) {
    search(0, r, 0);
  }

  // Build exact uncropped unit-height coordinates (total height == 1.0, total width == 1 / bestSigma)
  const blockW = 1 / bestSigma;
  const tiles: Array<{
    id: string;
    aspectRatio: number;
    orientation: MediaOrientation;
    x: number;
    y: number;
    w: number;
    h: number;
  }> = [];

  let y = 0;
  for (const [start, end] of bestSlices) {
    const sumR = prefixR[end] - prefixR[start];
    const rowH = (1 / sumR) / bestSigma;
    let x = 0;
    for (let k = start; k < end; k += 1) {
      const it = items[k];
      const tileW = rowH * it.aspectRatio;
      tiles.push({
        id: it.id,
        aspectRatio: it.aspectRatio,
        orientation: it.orientation,
        x,
        y,
        w: tileW,
        h: rowH,
      });
      x += tileW;
    }
    y += rowH;
  }

  return { widthPerHeight: blockW, tiles };
}

/**
 * Compute an exact UNCROPPED (0% zoom, 0% cut-off, 0% distortion) Full-Screen Mosaic
 * that packs mixed portrait & landscape videos edge-to-edge to maximize screen coverage inside W x H.
 *
 * Guarantees:
 * - Every single tile satisfies widthPx / heightPx === exact native aspectRatio (aspectDistortion === 1.0).
 * - Zero cropping, zero zooming, zero stretching: 100% of every video frame is always visible.
 * - Zero gaps between tiles, zero overlap, zero overflow outside [0, W] x [0, H].
 * - Evaluates Multi-Row, 2-Column Split, and Orientation-Grouped 2-Column Split (e.g. full-height
 *   portrait column flush beside stacked landscape/portrait rows) to pick maximum screen coverage.
 */
export function computeFullscreenUncroppedLayout(
  items: SeamlessMediaInput[],
  viewportWidthInput: number,
  viewportHeightInput: number,
): FullscreenMosaicResult {
  const W = Math.max(240, Math.floor(Number(viewportWidthInput) || 1280));
  const H = Math.max(200, Math.floor(Number(viewportHeightInput) || 720));

  if (items.length === 0) {
    return {
      viewportWidth: W,
      viewportHeight: H,
      tiles: [],
      maxAspectDistortion: 1,
      coverageRatio: 0,
    };
  }

  const normalized: NormalizedFsItem[] = items.map((item) => {
    const ar = resolveSafeAspectRatio(item.width, item.height, item.aspectRatio);
    return {
      id: item.id,
      aspectRatio: ar,
      orientation: classifyOrientation(ar),
    };
  });

  const screenRatio = W / H;

  type UnitCandidate = {
    totalW: number;
    totalH: number;
    coverage: number;
    tiles: Array<{
      id: string;
      aspectRatio: number;
      orientation: MediaOrientation;
      x: number;
      y: number;
      w: number;
      h: number;
    }>;
  };

  let best: UnitCandidate | null = null;

  const consider = (
    totalW: number,
    totalH: number,
    tiles: UnitCandidate['tiles'],
  ) => {
    if (totalW <= 0 || totalH <= 0) return;
    // Scale uniformly to fit inside W x H without any cropping or distortion
    const scale = Math.min(W / totalW, H / totalH);
    const usedArea = tiles.reduce((acc, t) => acc + (t.w * scale) * (t.h * scale), 0);
    const coverage = usedArea / (W * H);
    if (!best || coverage > best.coverage + 0.002) {
      best = { totalW, totalH, coverage, tiles };
    }
  };

  // Candidate 1: Single flush multi-row uncropped block
  const single = solveExactUncroppedBlock(normalized, screenRatio);
  consider(single.widthPerHeight, 1, single.tiles);

  // Helper: evaluate Left Block + Right Block sharing exact height 1.0, flush edge-to-edge
  const tryVerticalSplit = (leftItems: NormalizedFsItem[], rightItems: NormalizedFsItem[]) => {
    if (leftItems.length === 0 || rightItems.length === 0) return;
    const sumL = leftItems.reduce((a, x) => a + x.aspectRatio, 0);
    const sumR = rightItems.reduce((a, x) => a + x.aspectRatio, 0);
    const fracs = [
      Math.min(0.82, Math.max(0.18, sumL / Math.max(0.01, sumL + sumR))),
      0.28,
      0.38,
      0.5,
      0.62,
      0.72,
    ];
    for (const frac of fracs) {
      const targetLeftW = screenRatio * frac;
      const leftSol = solveExactUncroppedBlock(leftItems, targetLeftW);
      const remainingW = Math.max(0.25, screenRatio - leftSol.widthPerHeight);
      const rightSol = solveExactUncroppedBlock(rightItems, remainingW);

      const merged = [
        ...leftSol.tiles,
        ...rightSol.tiles.map((t) => ({ ...t, x: t.x + leftSol.widthPerHeight })),
      ];
      consider(leftSol.widthPerHeight + rightSol.widthPerHeight, 1, merged);
    }
  };

  // Candidate 2: 2-Column split in natural slot order
  if (normalized.length >= 2 && normalized.length <= 12) {
    for (let split = 1; split < normalized.length; split += 1) {
      tryVerticalSplit(normalized.slice(0, split), normalized.slice(split));
    }
  }

  // Candidate 3: Orientation-grouped 2-Column split (e.g., 1..3 full-height portraits flush beside rest)
  const portraits = normalized.filter((x) => x.orientation === 'portrait');
  const nonPortraits = normalized.filter((x) => x.orientation !== 'portrait');
  if (portraits.length > 0 && nonPortraits.length > 0) {
    tryVerticalSplit(nonPortraits, portraits);
    tryVerticalSplit(portraits, nonPortraits);
    // Also test putting k full-height portrait columns on left and mixing remaining portraits + landscapes on right
    for (let k = 1; k <= Math.min(3, portraits.length); k += 1) {
      const leftCols = portraits.slice(0, k);
      const rightMix = [...nonPortraits, ...portraits.slice(k)];
      if (rightMix.length > 0) {
        tryVerticalSplit(leftCols, rightMix);
        tryVerticalSplit(rightMix, leftCols);
      }
    }
  }

  const chosen: UnitCandidate = best ?? {
    totalW: single.widthPerHeight,
    totalH: 1,
    coverage: 0,
    tiles: single.tiles,
  };

  const scale = Math.min(W / chosen.totalW, H / chosen.totalH);
  const renderedW = chosen.totalW * scale;
  const renderedH = chosen.totalH * scale;
  const offsetX = Math.max(0, (W - renderedW) / 2);
  const offsetY = Math.max(0, (H - renderedH) / 2);

  const finalizedTiles: FullscreenMosaicTile[] = chosen.tiles.map((t) => {
    const xPx = offsetX + t.x * scale;
    const yPx = offsetY + t.y * scale;
    const widthPx = t.w * scale;
    const heightPx = t.h * scale;
    return {
      id: t.id,
      aspectRatio: t.aspectRatio,
      orientation: t.orientation,
      xPx,
      yPx,
      widthPx,
      heightPx,
      leftPct: (xPx / W) * 100,
      topPct: (yPx / H) * 100,
      widthPct: (widthPx / W) * 100,
      heightPct: (heightPx / H) * 100,
      aspectDistortion: 1.0,
    };
  });

  const coveredArea = finalizedTiles.reduce((acc, t) => acc + t.widthPx * t.heightPx, 0);

  return {
    viewportWidth: W,
    viewportHeight: H,
    tiles: finalizedTiles,
    maxAspectDistortion: 1.0,
    coverageRatio: coveredArea / (W * H),
  };
}

export interface SeamlessFlatRect {
  id: string;
  aspectRatio: number;
  leftPx: number;
  topPx: number;
  widthPx: number;
  heightPx: number;
}

/**
 * Flatten justified rows into absolute coordinates inside a single container so React can
 * smoothly transition between normal Frameless View Mode and Full-Screen Mode without ever
 * unmounting or reloading `<video>` or live MJPEG `<img>` elements.
 */
export function flattenSeamlessRowsToRects(
  layout: SeamlessWallLayoutResult,
  gapPx = 0,
): Map<string, SeamlessFlatRect> {
  const map = new Map<string, SeamlessFlatRect>();
  let yCursor = 0;
  for (const row of layout.rows) {
    let xCursor = row.justified ? 0 : Math.max(0, (layout.containerWidth - row.rowWidthPx) / 2);
    for (let i = 0; i < row.tiles.length; i += 1) {
      const t = row.tiles[i];
      map.set(t.id, {
        id: t.id,
        aspectRatio: t.aspectRatio,
        leftPx: xCursor,
        topPx: yCursor,
        widthPx: t.widthPx,
        heightPx: t.heightPx,
      });
      xCursor += t.widthPx + (i < row.tiles.length - 1 ? gapPx : 0);
    }
    yCursor += row.heightPx + gapPx;
  }
  return map;
}
