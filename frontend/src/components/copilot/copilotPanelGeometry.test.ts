import { afterEach, describe, expect, it, vi } from 'vitest';
import { fitPanelSize, panelArea, placePanel, resolvePanel, samePanel, type PanelArea } from './copilotPanelGeometry';

const DESKTOP: PanelArea = { left: 8, top: 72, width: 1488, height: 698 };
const LAPTOP: PanelArea = { left: 8, top: 72, width: 1350, height: 570 };
const TINY: PanelArea = { left: 8, top: 72, width: 200, height: 180 };

function inside(area: PanelArea, panel: { position: { x: number; y: number }; size: { width: number; height: number } }): boolean {
  const { x, y } = panel.position;
  const { width, height } = panel.size;
  return x >= area.left && y >= area.top && x + width <= area.left + area.width && y + height <= area.top + area.height;
}

describe('copilot panel geometry', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('docks a panel without stored geometry to the bottom right below the app bar', () => {
    expect(resolvePanel({}, DESKTOP)).toEqual({ size: { width: 560, height: 680 }, position: { x: 936, y: 90 } });
  });

  it('shrinks the preferred size to a short viewport instead of running past its bottom', () => {
    const panel = resolvePanel({}, LAPTOP);
    expect(panel.size).toEqual({ width: 560, height: 570 });
    expect(panel.position).toEqual({ x: 798, y: 72 });
    expect(inside(LAPTOP, panel)).toBe(true);
  });

  it('fits a size stored on a larger screen before placing the panel', () => {
    const panel = resolvePanel({ x: 656, y: 108, width: 648, height: 900 }, DESKTOP);
    expect(panel).toEqual({ size: { width: 648, height: 698 }, position: { x: 656, y: 72 } });
    expect(inside(DESKTOP, panel)).toBe(true);
  });

  it('pulls a stored position back into the area', () => {
    expect(resolvePanel({ x: 5000, y: -40 }, DESKTOP).position).toEqual({ x: 936, y: 72 });
    expect(resolvePanel({ x: 5000, y: 5000 }, DESKTOP).position).toEqual({ x: 936, y: 90 });
  });

  it('ignores geometry that is not a pair of finite numbers', () => {
    expect(resolvePanel({ x: NaN, y: 10, width: 'wide', height: 500 }, DESKTOP)).toEqual(resolvePanel({}, DESKTOP));
    expect(resolvePanel({ x: 10, y: 20, width: Infinity, height: 500 }, DESKTOP).size).toEqual({ width: 560, height: 680 });
  });

  it('never grows a panel beyond an area smaller than its minimum', () => {
    const panel = resolvePanel({ width: 560, height: 680 }, TINY);
    expect(panel.size).toEqual({ width: 200, height: 180 });
    expect(panel.position).toEqual({ x: 8, y: 72 });
  });

  it('keeps a dragged panel inside the area whatever size it has', () => {
    expect(placePanel({ x: -500, y: 5000 }, { width: 400, height: 300 }, DESKTOP)).toEqual({ x: 8, y: 470 });
    expect(placePanel(null, { width: 400, height: 300 }, DESKTOP)).toEqual({ x: 1096, y: 470 });
  });

  it('reports whether two geometries differ', () => {
    const panel = resolvePanel({}, DESKTOP);
    expect(samePanel(panel, { ...panel, size: { ...panel.size } })).toBe(true);
    expect(samePanel(panel, resolvePanel({ x: 100, y: 100 }, DESKTOP))).toBe(false);
  });

  it('measures the area below the 64px app bar with an 8px margin', () => {
    vi.stubGlobal('window', { innerWidth: 1504, innerHeight: 778 });
    expect(panelArea()).toEqual(DESKTOP);
    expect(fitPanelSize(null, panelArea())).toEqual({ width: 560, height: 680 });
  });
});
