import type { ProteinTemplateUpload } from '../../types/models';
import { extractResidueCAPoints, type PocketBox } from '../../utils/pocketBox';
import { extractProteinChainResidueIndexMap } from '../../utils/structureParser';

export function targetPocketPoints({ content, format, chainId }: ProteinTemplateUpload) {
  const index = extractProteinChainResidueIndexMap(content, format)[chainId];
  if (!index) return [];
  return Array.from(extractResidueCAPoints(content, format).values())
    .filter(atom => atom.chainId === chainId && index[atom.residue] > 0)
    .map(atom => ({ ...atom, position: index[atom.residue] }));
}

export function positionsInBox(points: ReturnType<typeof targetPocketPoints>, box: PocketBox) {
  return points.filter(({ x, y, z }) =>
    Math.abs(x - box.centerX) <= box.sizeX / 2 &&
    Math.abs(y - box.centerY) <= box.sizeY / 2 &&
    Math.abs(z - box.centerZ) <= box.sizeZ / 2
  ).map(point => point.position);
}
