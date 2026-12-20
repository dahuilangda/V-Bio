export function isShortPeptide(unit: any): boolean {
  const hierarchy = unit.model?.atomicHierarchy;
  if (unit.kind !== 0 || !hierarchy || unit.elements.length < 8) return false;
  const residues = new Map<number, number>();
  const chain = hierarchy.chainAtomSegments.index[unit.elements[0]];
  for (const atom of unit.elements) {
    if (hierarchy.chainAtomSegments.index[atom] !== chain) return false;
    const index = hierarchy.residueAtomSegments.index[atom];
    const name = hierarchy.atoms.label_atom_id.value(atom);
    const bit = name === 'N' ? 1 : name === 'CA' ? 2 : name === 'C' ? 4 : name === 'O' ? 8 : 0;
    residues.set(index, (residues.get(index) ?? 0) | bit);
    if (residues.size > 30) return false;
  }
  return residues.size >= 2 && [...residues.values()].every((mask) => mask === 15);
}

export async function showCompleteModifiedPeptides(viewer: any) {
  const lib = (globalThis as any).molstar?.lib?.structure;
  const plugin = viewer?.plugin;
  const entries = plugin?.managers?.structure?.hierarchy?.current?.structures;
  if (!lib?.StructureElement?.Bundle || !entries?.length) return;
  const update = plugin.state.data.build();
  let changed = false;
  for (const entry of entries) {
    const component = (kind: string) => entry.components.find((item: any) =>
      item.cell.transform.tags?.includes('structure-component-static-' + kind));
    const modified = component('non-standard');
    const polymer = component('polymer');
    const root = entry.cell.obj?.data;
    if (!modified || !polymer || !root || modified.cell.params.values.type.name !== 'static') continue;
    const peptideIds = new Set<number>();
    const sticks = modified.cell.obj.data.units.map((unit: any) => {
      const full = root.unitMap.get(unit.id);
      if (!full || !isShortPeptide(full)) return unit;
      peptideIds.add(unit.id);
      return full;
    });
    if (!peptideIds.size) continue;
    const ribbons = polymer.cell.obj.data.units.filter((unit: any) => !peptideIds.has(unit.id));
    const replace = (item: any, units: any[]) => {
      if (!units.length) {
        update.delete(item.cell.transform.ref);
        return;
      }
      const selection = lib.Structure.create(units, { parent: root });
      const params = lib.StructureElement.Bundle.fromSubStructure(root, selection);
      update.to(item.cell.transform.ref).update({
        type: { name: 'bundle', params },
        label: item.cell.obj.label,
        nullIfEmpty: true
      });
    };
    replace(modified, sticks);
    replace(polymer, ribbons);
    changed = true;
  }
  if (changed) await update.commit({ revertOnError: true });
}
