export const ORAL_DELIVERY_MIN_LENGTH = 6;
export const ORAL_DELIVERY_BICYCLIC_MIN_LENGTH = 8;
export const ORAL_DELIVERY_MAX_LENGTH = 12;
export const ORAL_DELIVERY_RESIDUES = 'A V L I F P';

export function oralDeliveryLength(value: number, enabled: boolean, floor: number = ORAL_DELIVERY_MIN_LENGTH): number {
  if (!enabled) return value;
  return Math.min(ORAL_DELIVERY_MAX_LENGTH, Math.max(floor, value));
}

export function oralDeliveryLengthWindow(lower: number, upper: number, floor: number): { min: number; max: number } {
  return {
    min: lower > ORAL_DELIVERY_MAX_LENGTH ? floor : oralDeliveryLength(lower, true, floor),
    max: oralDeliveryLength(upper, true, floor)
  };
}
