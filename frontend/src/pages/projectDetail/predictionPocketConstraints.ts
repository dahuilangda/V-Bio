import type { PocketConstraint, PredictionConstraint } from '../../types/models';
import { buildDefaultConstraint } from './constraintWorkspaceUtils';

export function pocketPositions(constraints: PredictionConstraint[], target: string, binder: string | null) {
  return constraints.flatMap((item) =>
    item.type === 'pocket' && item.binder === binder
      ? item.contacts.filter(([chain]) => chain === target).map(([, position]) => position)
      : []
  );
}

export function togglePocketResidue(
  constraints: PredictionConstraint[], target: string, binder: string, position: number
): PredictionConstraint[] {
  if (!target || !binder || target === binder || !Number.isInteger(position) || position < 1) return constraints;
  const selected = pocketPositions(constraints, target, binder);
  return replacePocketPositions(constraints, target, binder,
    selected.includes(position) ? selected.filter(value => value !== position) : [...selected, position]);
}

export function replacePocketPositions(
  constraints: PredictionConstraint[], target: string, binder: string, positions: number[]
): PredictionConstraint[] {
  if (!target || !binder || target === binder) return constraints;
  const pending = new Set(positions.filter(value => Number.isInteger(value) && value > 0));
  const matches = (item: PredictionConstraint): item is PocketConstraint => item.type === 'pocket' && item.binder === binder;
  const pocket = constraints.find(item => matches(item) && item.contacts.some(([chain]) => chain === target))
    ?? constraints.find(matches);
  const current = constraints.flatMap<PredictionConstraint>(item => {
    if (!matches(item)) return [item];
    const contacts = item.contacts.filter(([chain, position]) => chain !== target || pending.delete(position));
    return contacts.length || item === pocket ? [{ ...item, contacts }] : [];
  });
  const additions = Array.from(pending, (position): [string, number] => [target, position]);
  if (pocket) {
    return current.flatMap<PredictionConstraint>(item => {
      if (item.id !== pocket.id || !matches(item)) return [item];
      const contacts = [...item.contacts, ...additions];
      return contacts.length ? [{ ...item, contacts }] : [];
    });
  }
  if (!additions.length) return constraints;
  const created = buildDefaultConstraint({
    preferredType: 'pocket',
    picked: { chainId: target, residue: additions[0][1] },
    activeChainInfos: [{ id: target }, { id: binder }],
    ligandChainOptions: [{ id: binder }],
    isBondOnlyBackend: false
  });
  return created.type === 'pocket' ? [...constraints, { ...created, contacts: additions }] : constraints;
}
