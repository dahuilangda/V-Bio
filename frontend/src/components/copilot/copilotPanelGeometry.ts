import { TOP_CHROME_PX } from './copilotSessionState';

export interface PanelSize {
  width: number;
  height: number;
}

export interface PanelPosition {
  x: number;
  y: number;
}

export interface PanelGeometry {
  position: PanelPosition;
  size: PanelSize;
}

export interface PanelArea {
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface StoredPanelGeometry {
  x?: unknown;
  y?: unknown;
  width?: unknown;
  height?: unknown;
}

const MARGIN = 8;
const PREFERRED_SIZE: PanelSize = { width: 560, height: 680 };
const MINIMUM_SIZE: PanelSize = { width: 280, height: 240 };

function clamp(value: number, low: number, high: number): number {
  return Math.min(Math.max(value, low), high);
}

function sizeOf(stored: StoredPanelGeometry): PanelSize | null {
  const width = Number(stored.width);
  const height = Number(stored.height);
  return Number.isFinite(width) && Number.isFinite(height) ? { width, height } : null;
}

function positionOf(stored: StoredPanelGeometry): PanelPosition | null {
  const x = Number(stored.x);
  const y = Number(stored.y);
  return Number.isFinite(x) && Number.isFinite(y) ? { x, y } : null;
}

export function panelArea(): PanelArea {
  return {
    left: MARGIN,
    top: TOP_CHROME_PX + MARGIN,
    width: Math.max(0, window.innerWidth - 2 * MARGIN),
    height: Math.max(0, window.innerHeight - TOP_CHROME_PX - 2 * MARGIN)
  };
}

export function fitPanelSize(size: PanelSize | null, area: PanelArea): PanelSize {
  return {
    width: clamp(size?.width ?? PREFERRED_SIZE.width, Math.min(MINIMUM_SIZE.width, area.width), area.width),
    height: clamp(size?.height ?? PREFERRED_SIZE.height, Math.min(MINIMUM_SIZE.height, area.height), area.height)
  };
}

export function placePanel(position: PanelPosition | null, size: PanelSize, area: PanelArea): PanelPosition {
  return {
    x: clamp(position?.x ?? area.left + area.width - size.width, area.left, area.left + area.width - size.width),
    y: clamp(position?.y ?? area.top + area.height - size.height, area.top, area.top + area.height - size.height)
  };
}

export function resolvePanel(stored: StoredPanelGeometry, area: PanelArea): PanelGeometry {
  const size = fitPanelSize(sizeOf(stored), area);
  return { size, position: placePanel(positionOf(stored), size, area) };
}

export function samePanel(left: PanelGeometry, right: PanelGeometry): boolean {
  return left.position.x === right.position.x && left.position.y === right.position.y
    && left.size.width === right.size.width && left.size.height === right.size.height;
}
