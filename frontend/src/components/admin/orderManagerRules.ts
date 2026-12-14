// The rules of the order manager: what the screen offers and how it labels an
// order.
//
// The screen itself is React, so it is checked in the browser journey. What is
// checked here is the plain logic that decides what the screen offers.

import type { AdminOrderStatus } from '../../lib/adminOrderTypes.ts';

/** The statuses an admin may pick in the filter, in the order of the life of an order. */
export const ORDER_STATUS_OPTIONS: readonly { value: AdminOrderStatus; label: string }[] = [
  { value: 'pending', label: 'অপেক্ষমাণ' },
  { value: 'confirmed', label: 'নিশ্চিত' },
  { value: 'processing', label: 'প্রস্তুত হচ্ছে' },
  { value: 'ready_for_dispatch', label: 'পাঠানোর জন্য প্রস্তুত' },
  { value: 'shipped', label: 'পাঠানো হয়েছে' },
  { value: 'out_for_delivery', label: 'ডেলিভারির পথে' },
  { value: 'delivered', label: 'ডেলিভার হয়েছে' },
  { value: 'cancelled', label: 'বাতিল' },
  { value: 'returned', label: 'ফেরত হয়েছে' },
  { value: 'refunded', label: 'ফেরত দেওয়া হয়েছে' },
];

/** The Bangla label of a status. An unknown status shows its own name. */
export function orderStatusLabel(status: string): string {
  const found = ORDER_STATUS_OPTIONS.find((option) => option.value === status);
  return found ? found.label : status;
}

/** The money, written the way a shop reads it. */
export function formatMoney(amount: number): string {
  return `৳${amount.toFixed(2)}`;
}

/** The one line of an address, out of the parts that are actually there. */
export function formatDeliveryAddress(delivery: {
  recipientName: string | null;
  addressLine: string | null;
  area: string | null;
  district: string | null;
  zoneName: string;
}): string {
  const local = [delivery.area, delivery.district].filter((part) => part && part.trim() !== '').join(', ');
  return [delivery.recipientName, delivery.addressLine, local, delivery.zoneName]
    .filter((part) => part && part.trim() !== '')
    .join(' — ');
}

/** The page an offset is on, and how many pages there are. */
export function orderPage(offset: number, limit: number, total: number): { page: number; pages: number } {
  // A broken page size would divide by zero. One row per page is the safe
  // reading: it never shows a page that does not exist.
  const size = limit > 0 ? limit : 1;
  return {
    page: Math.floor(Math.max(0, offset) / size) + 1,
    pages: Math.max(1, Math.ceil(Math.max(0, total) / size)),
  };
}
