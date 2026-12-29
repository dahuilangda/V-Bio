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
  const matches = (item: PredictionConstraint): item is PocketConstraint => item.type === 'pocket' && item.binder === binder;
  if (pocketPositions(constraints, target, binder).includes(position)) {
    return constraints.flatMap<PredictionConstraint>((item) => {
      if (!matches(item)) return [item];
      const contacts = item.contacts.filter(([chain, index]) => chain !== target || index !== position);
      if (contacts.length === item.contacts.length) return [item];
      return contacts.length ? [{ ...item, contacts }] : [];
    });
  }
  const pocket = constraints.find((item) => matches(item) && item.contacts.some(([chain]) => chain === target))
    ?? constraints.find(matches);
  if (pocket) {
    const contact: [string, number] = [target, position];
    return constraints.map((item) => item === pocket && matches(item)
      ? { ...item, contacts: [...item.contacts, contact] }
      : item);
  }
  return [...constraints, buildDefaultConstraint({
    preferredType: 'pocket',
    picked: { chainId: target, residue: position },
    activeChainInfos: [{ id: target }, { id: binder }],
    ligandChainOptions: [{ id: binder }],
    isBondOnlyBackend: false
  })];
}
