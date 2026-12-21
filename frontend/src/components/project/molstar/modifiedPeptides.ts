export function needsPeptideSticks(unit: any, polymerUnit?: any): boolean {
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
  if (residues.size < 2 || polymerUnit?.polymerElements?.length === residues.size) return false;
  return [...residues.values()].every((mask) => mask === 15);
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
    if (!modified || !root || modified.cell.params.values.type.name !== 'static') continue;
    const traced = polymer?.cell.obj.data.unitMap;
    let expanded = false;
    const sticks = modified.cell.obj.data.units.map((unit: any) => {
      const full = root.unitMap.get(unit.id);
      if (!full || unit.elements.length === full.elements.length || !needsPeptideSticks(full, traced?.get(unit.id))) {
        return unit;
      }
      expanded = true;
      return full;
    });
    if (!expanded) continue;
    const selection = lib.Structure.create(sticks, { parent: root });
    const params = lib.StructureElement.Bundle.fromSubStructure(root, selection);
    update.to(modified.cell.transform.ref).update({
      type: { name: 'bundle', params },
      label: modified.cell.obj.label,
      nullIfEmpty: true
    });
    changed = true;
  }
  if (changed) await update.commit({ revertOnError: true });
}
