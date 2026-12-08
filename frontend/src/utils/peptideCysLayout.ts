
export type CysLayoutMode = 'auto' | 'ring' | 'ratio' | 'absolute';

export interface RingLayoutParams {
  ring1: number;
  ring2: number;
}

export interface RatioLayoutParams {
  pct1: number;
  pct2: number;
  pct3: number;
}

export interface AbsoluteLayoutParams {
  cys1: number;
  cys2: number;
  cys3: number;
}

export interface CysLayoutParams {
  ring: RingLayoutParams;
  ratio: RatioLayoutParams;
  absolute: AbsoluteLayoutParams;
}

export const MIN_RING_SIZE = 1;
export const MIN_ANCHOR_GAP = 2;

export function roundHalfUp(value: number): number {
  return Math.floor(value + 0.5);
}

export function clampInt(value: number, minValue: number, maxValue: number): number {
  return Math.max(minValue, Math.min(maxValue, Math.floor(value)));
}

export function minFeasibleLength(
  mode: CysLayoutMode,
  params: CysLayoutParams,
  fixTerminalCys: boolean
): number {
  if (mode === 'ring') {
    return params.ring.ring1 + params.ring.ring2 + 3;
  }
  if (mode === 'ratio') {
    for (let length = 5; length <= 120; length += 1) {
      if (resolveAnchorsAtLength(mode, params, length, fixTerminalCys)) return length;
    }
    return 121;
  }
  if (mode === 'absolute') {
    return params.absolute.cys3;
  }
  return 5;
}

export function resolveAnchorsAtLength(
  mode: CysLayoutMode,
  params: CysLayoutParams,
  length: number,
  fixTerminalCys: boolean
): [number, number, number] | null {
  if (!Number.isFinite(length) || length < 5) return null;
  if (mode === 'ring') {
    const cys3 = length;
    const cys2 = cys3 - params.ring.ring2 - 1;
    const cys1 = cys2 - params.ring.ring1 - 1;
    if (cys1 < 1) return null;
    return [cys1, cys2, cys3];
  }
  if (mode === 'ratio') {
    const { pct1, pct2, pct3 } = params.ratio;
    const cys1 = clampInt(roundHalfUp((pct1 / 100) * length), 1, length);
    let cys2 = clampInt(roundHalfUp((pct2 / 100) * length), 1, length);
    let cys3 = fixTerminalCys
      ? length
      : clampInt(roundHalfUp((pct3 / 100) * length), 1, length);
    cys2 = Math.max(cys2, cys1 + MIN_ANCHOR_GAP);
    cys3 = Math.max(cys3, cys2 + MIN_ANCHOR_GAP);
    if (cys3 > length) return null;
    return [cys1, cys2, cys3];
  }
  if (mode === 'absolute') {
    const { cys1, cys2, cys3 } = params.absolute;
    if (cys3 > length || cys2 > length || cys1 > length) return null;
    return [cys1, cys2, cys3];
  }
  const interior = Math.max(2, Math.floor((length - 1) / 2) + 1);
  return [1, Math.min(interior, length - 1), length];
}

export function anchorsAcrossRange(
  mode: CysLayoutMode,
  params: CysLayoutParams,
  minLength: number,
  maxLength: number,
  fixTerminalCys: boolean
): Array<{ length: number; anchors: [number, number, number] | null }> {
  const rows: Array<{ length: number; anchors: [number, number, number] | null }> = [];
  for (let length = minLength; length <= maxLength; length += 1) {
    rows.push({ length, anchors: resolveAnchorsAtLength(mode, params, length, fixTerminalCys) });
  }
  return rows;
}

export function validateCysLayout(params: {
  mode: CysLayoutMode;
  layout: CysLayoutParams;
  lengthMin: number;
  lengthMax: number;
  fixTerminalCys: boolean;
}): string | null {
  const { mode, layout, lengthMin, lengthMax, fixTerminalCys } = params;
  if (lengthMin > lengthMax) {
    return `Invalid length range: minimum ${lengthMin} is greater than maximum ${lengthMax}.`;
  }
  if (mode === 'ring') {
    if (layout.ring.ring1 < MIN_RING_SIZE || layout.ring.ring2 < MIN_RING_SIZE) {
      return `Each ring must be at least ${MIN_RING_SIZE} residue.`;
    }
    const core = minFeasibleLength('ring', layout, fixTerminalCys);
    if (core > lengthMax) {
      return `Ring 1 (${layout.ring.ring1}) + ring 2 (${layout.ring.ring2}) + the 3 Cys anchors need at least ${core} residues, above the maximum length of ${lengthMax}.`;
    }
    return null;
  }
  if (mode === 'ratio') {
    const { pct1, pct2, pct3 } = layout.ratio;
    if (pct1 < 0 || pct2 < 0 || pct3 < 0 || pct1 > 100 || pct2 > 100 || pct3 > 100) {
      return 'Percentages must be between 0 and 100.';
    }
    const feasible = minFeasibleLength('ratio', layout, fixTerminalCys);
    if (feasible > lengthMax) {
      return `At the maximum length of ${lengthMax}, these percentages cannot place the three Cys at least ${MIN_ANCHOR_GAP} residues apart. Spread the percentages further apart or increase the maximum length.`;
    }
    return null;
  }
  if (mode === 'absolute') {
    if (lengthMin !== lengthMax) {
      return 'Absolute positions need a fixed length: set minimum and maximum to the same value.';
    }
    const { cys1, cys2, cys3 } = layout.absolute;
    if (cys3 > lengthMax) {
      return `Cys 3 position ${cys3} is beyond the peptide length of ${lengthMax}.`;
    }
    if (!(cys1 < cys2 && cys2 < cys3)) {
      return 'Cys positions must be strictly increasing.';
    }
    if (cys2 - cys1 < MIN_ANCHOR_GAP || cys3 - cys2 < MIN_ANCHOR_GAP) {
      return `Adjacent Cys must be at least ${MIN_ANCHOR_GAP} residues apart.`;
    }
    return null;
  }
  return null;
}

export function cysLayoutRangeNotice(params: {
  mode: CysLayoutMode;
  layout: CysLayoutParams;
  lengthMin: number;
  lengthMax: number;
  fixTerminalCys: boolean;
}): string | null {
  const { mode, layout, lengthMin, fixTerminalCys } = params;
  if (mode === 'ring') {
    const core = minFeasibleLength('ring', layout, fixTerminalCys);
    if (lengthMin < core) {
      return `The rings need ${core} residues, so the effective minimum length is ${core}.`;
    }
    return null;
  }
  if (mode === 'ratio') {
    const feasible = minFeasibleLength('ratio', layout, fixTerminalCys);
    if (lengthMin < feasible) {
      return `Three Cys cannot fit below ${feasible} residues, so the effective minimum length is ${feasible}.`;
    }
    return null;
  }
  return null;
}

export function convertLayoutParams(
  from: CysLayoutMode,
  to: CysLayoutMode,
  params: CysLayoutParams,
  referenceLength: number,
  fixTerminalCys: boolean
): CysLayoutParams {
  const anchors = resolveAnchorsAtLength(from, params, referenceLength, fixTerminalCys);
  if (!anchors) return params;
  const [cys1, cys2, cys3] = anchors;
  const next: CysLayoutParams = { ...params };
  if (to === 'ring') {
    next.ring = {
      ring1: Math.max(MIN_RING_SIZE, cys2 - cys1 - 1),
      ring2: Math.max(MIN_RING_SIZE, cys3 - cys2 - 1)
    };
  } else if (to === 'ratio') {
    next.ratio = {
      pct1: clampInt((cys1 / referenceLength) * 100, 0, 100),
      pct2: clampInt((cys2 / referenceLength) * 100, 0, 100),
      pct3: clampInt((cys3 / referenceLength) * 100, 0, 100)
    };
  } else if (to === 'absolute') {
    next.absolute = { cys1, cys2, cys3 };
  }
  return next;
}

export function defaultLayoutParams(referenceLength: number): CysLayoutParams {
  const cys3 = referenceLength;
  const cys2 = Math.min(8, Math.max(3, cys3 - 7));
  return {
    ring: { ring1: 4, ring2: 6 },
    ratio: { pct1: Math.round((3 / cys3) * 100), pct2: Math.round((cys2 / cys3) * 100), pct3: 100 },
    absolute: { cys1: 3, cys2, cys3 }
  };
}
