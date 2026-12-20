import { afterEach, expect, it, vi } from 'vitest';
import { isShortPeptide, showCompleteModifiedPeptides } from './modifiedPeptides';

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
  expect(isShortPeptide(chain(1, 11))).toBe(true);
  expect(isShortPeptide(chain(1, 165))).toBe(false);
  expect(isShortPeptide(chain(1, 11, ['N', 'CA', 'C', 'S']))).toBe(false);
  const split = chain(1, 8);
  split.model.atomicHierarchy.chainAtomSegments.index[8] = 2;
  expect(isShortPeptide(split)).toBe(false);
});

it('moves the complete modified peptide to sticks while preserving receptor modifications', async () => {
  const receptor = chain(0, 165);
  const peptide = chain(1, 11);
  const fragment = (unit: typeof peptide) => ({ ...unit, elements: unit.elements.slice(0, 4) });
  const root = { unitMap: new Map([[0, receptor], [1, peptide]]) };
  const component = (ref: string, units: unknown[]) => ({
    cell: {
      transform: { ref, tags: ['structure-component-static-' + ref] },
      obj: { data: { units } },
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
  expect(changes.get('polymer')).toEqual([receptor]);
  expect(changes.get('non-standard')).toEqual([fragment(receptor), peptide]);
  expect(update.commit).toHaveBeenCalledOnce();
});
