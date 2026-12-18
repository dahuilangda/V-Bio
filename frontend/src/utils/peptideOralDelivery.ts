export const ORAL_DELIVERY_MIN_LENGTH = 6;
export const ORAL_DELIVERY_MAX_LENGTH = 12;
export const ORAL_DELIVERY_RESIDUES = 'A V L I F P';

export function oralDeliveryLength(value: number, enabled: boolean): number {
  if (!enabled) return value;
  return Math.min(ORAL_DELIVERY_MAX_LENGTH, Math.max(ORAL_DELIVERY_MIN_LENGTH, value));
}
