// The confirmation of the order just placed, kept for this browser tab only so a refresh of the confirmation page
// still shows it. It contains the masked data of the API answer only (no full phone, no address line).
import type { KeyValueStore } from './attempt.ts';
import { parseOrderConfirmation } from './checkoutTypes.ts';
import type { OrderConfirmation } from './checkoutTypes.ts';

const STORAGE_KEY = 'asala.lastOrder.v1';

export function saveLastOrder(store: KeyValueStore | null, order: OrderConfirmation): void {
  try {
    store?.setItem(STORAGE_KEY, JSON.stringify(order));
  } catch {
    /* ignore */
  }
}

export function loadLastOrder(store: KeyValueStore | null): OrderConfirmation | null {
  try {
    const raw = store?.getItem(STORAGE_KEY);
    return raw ? parseOrderConfirmation(JSON.parse(raw)) : null;
  } catch {
    return null;
  }
}
