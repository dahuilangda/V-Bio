import { useLayoutEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import type { PocketBox } from '../../../utils/pocketBox';

interface Scene {
  camera: {
    project: (out: number[], point: number[]) => number[];
    viewport: { width: number; height: number };
  };
  didDraw: { subscribe: (draw: () => void) => { unsubscribe: () => void } };
}

const edges = [[0, 1, 3, 2, 0], [4, 5, 7, 6, 4], [0, 4], [1, 5], [2, 6], [3, 7]];

export function PocketOutline({ scene, canvas, box }: { scene: Scene; canvas: HTMLCanvasElement; box: PocketBox }) {
  const path = useRef<SVGPathElement>(null);
  const draw = useRef<() => void>(() => {});

  useLayoutEffect(() => {
    const corners = Array.from({ length: 8 }, (_, i) => [
      box.centerX + (i & 1 ? 0.5 : -0.5) * box.sizeX,
      box.centerY + (i & 2 ? 0.5 : -0.5) * box.sizeY,
      box.centerZ + (i & 4 ? 0.5 : -0.5) * box.sizeZ
    ]);
    draw.current = () => {
      const line = path.current;
      const svg = line?.ownerSVGElement;
      const { width, height } = scene.camera.viewport;
      if (!svg || !line || !width || !height) return;
      const points = corners.map(corner => {
        const [x, y] = scene.camera.project([], corner);
        return x.toFixed(2) + ',' + (height - y).toFixed(2);
      });
      const data = edges.map(edge => 'M' + edge.map(i => points[i]).join('L')).join('');
      const view = '0 0 ' + width + ' ' + height;
      if (svg.getAttribute('viewBox') !== view) svg.setAttribute('viewBox', view);
      if (line.getAttribute('d') !== data) line.setAttribute('d', data);
    };
    draw.current();
  }, [scene, box]);

  useLayoutEffect(() => {
    const subscription = scene.didDraw.subscribe(() => draw.current());
    return () => subscription.unsubscribe();
  }, [scene]);

  if (!canvas.parentElement) return null;
  return createPortal(
    <svg className="pocket-outline" preserveAspectRatio="none" aria-hidden="true">
      <path ref={path} vectorEffect="non-scaling-stroke" />
    </svg>,
    canvas.parentElement
  );
}
