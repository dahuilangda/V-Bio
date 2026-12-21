import { afterEach, expect, it, vi } from 'vitest';
import { needsPeptideSticks, showCompleteModifiedPeptides } from './modifiedPeptides';

function chain(id: number, length: number, names = ['N', 'CA', 'C', 'O']) {
  const elements = Array.from({ length: length * names.length }, (_, i) => i);
  const atomicHierarchy = {
    atoms: { label_atom_id: { value: (i: number) => names[i % names.length] } },
    chainAtomSegments: { index: elements.map(() => id) },
    residueAtomSegments: { index: elements.map((i) => Math.floor(i / names.length)) }
  };
  return { id, kind: 0, elements, model: { atomicHierarchy } };
}

afterEach(() => vi.unstubAllGlobals());

it('requires a short single chain with complete peptide backbones', () => {
  expect(needsPeptideSticks(chain(1, 11))).toBe(true);
  expect(needsPeptideSticks(chain(1, 165))).toBe(false);
  expect(needsPeptideSticks(chain(1, 11, ['N', 'CA', 'C', 'S']))).toBe(false);
  const split = chain(1, 8);
  split.model.atomicHierarchy.chainAtomSegments.index[8] = 2;
  expect(needsPeptideSticks(split)).toBe(false);
});

it.each([0, 22, 26])('preserves the cartoon with %i traced residues', async (count) => {
  const receptor = chain(0, 165);
  const peptide = { ...chain(1, 26), polymerElements: Array.from({ length: count }, (_, i) => i * 4 + 1) };
  const fragment = (unit: typeof receptor) => ({ ...unit, elements: unit.elements.slice(0, 4) });
  const root = { unitMap: new Map([[0, receptor], [1, peptide]]) };
  const component = (ref: string, units: Array<typeof receptor>) => ({
    cell: {
      transform: { ref, tags: ['structure-component-static-' + ref] },
      obj: { data: { units, unitMap: new Map(units.map((unit) => [unit.id, unit])) } },
      params: { values: { type: { name: 'static' } } }
    }
  });
  const components = [
    component('polymer', [receptor, peptide]),
    component('non-standard', [fragment(receptor), fragment(peptide)])
  ];
  const structures = [{ cell: { obj: { data: root } }, components }];
  const changes = new Map();
  const update = {
    to: (ref: string) => ({ update: (value: any) => changes.set(ref, value.type.params) }),
    commit: vi.fn()
  };
  const structure = {
    Structure: { create: (units: unknown[]) => units },
    StructureElement: { Bundle: { fromSubStructure: (_: unknown, units: unknown[]) => units } }
  };
  vi.stubGlobal('molstar', { lib: { structure } });
  const plugin = {
    managers: { structure: { hierarchy: { current: { structures } } } },
    state: { data: { build: () => update } }
  };
  await showCompleteModifiedPeptides({ plugin });
  expect(changes.has('polymer')).toBe(false);
  if (count === 26) {
    expect(changes.size).toBe(0);
    expect(update.commit).not.toHaveBeenCalled();
    return;
  }
  expect(changes.get('non-standard')).toEqual([fragment(receptor), peptide]);
  expect(update.commit).toHaveBeenCalledOnce();
});
