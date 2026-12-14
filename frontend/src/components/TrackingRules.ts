// The plain rules of the public tracking screen.
//
// The screen itself is React, so it is checked in the browser journey. What is
// checked here is the plain logic that decides what the screen shows: the
// labels, the messages and the state machine of the form.
//
// Nothing here is a secret, and nothing here can reach the server: the screen
// never builds a URL or a body out of these rules.

/** The Bangla label of an order status. An unknown status shows its own name. */
export function trackingStatusLabel(status: string): string {
  const labels: Record<string, string> = {
    pending: 'অপেক্ষমাণ',
    confirmed: 'নিশ্চিত',
    processing: 'প্রস্তুত হচ্ছে',
    ready_for_dispatch: 'পাঠানোর জন্য প্রস্তুত',
    shipped: 'পাঠানো হয়েছে',
    out_for_delivery: 'ডেলিভারির পথে',
    delivered: 'ডেলিভার হয়েছে',
    cancelled: 'বাতিল',
    returned: 'ফেরত হয়েছে',
    refunded: 'ফেরত দেওয়া হয়েছে',
  };
  return labels[status] ?? status;
}

/** The Bangla label of the advance state. */
export function trackingAdvanceLabel(status: string): string {
  return status === 'advance_met' ? 'অগ্রিম পরিশোধিত' : 'অগ্রিম বাকি আছে';
}

/**
 * The messages the screen shows.
 *
 * The keys are stable, so the screen and the tests agree on them. A wrong
 * order number, a wrong phone and an order that does not exist all get the
 * **same** message: the screen must not help anybody guess an order.
 */
export const TRACKING_MESSAGES: Record<string, string> = {
  tracking_error_order_required: 'অর্ডার নম্বরটি লিখুন।',
  tracking_error_order_invalid: 'অর্ডার নম্বরটি সঠিক নয়। উদাহরণ: ASALA-000123',
  tracking_error_phone_required: 'ফোন নম্বরটি লিখুন।',
  tracking_error_phone_invalid: 'ফোন নম্বরটি সঠিক নয়।',
  tracking_error_unavailable: 'অর্ডার ট্র্যাকিং এখনো চালু হয়নি। একটু পরে আবার চেষ্টা করুন।',
  tracking_error_network: 'সার্ভারের সাথে যোগাযোগ করা যায়নি। ইন্টারনেট দেখে আবার চেষ্টা করুন।',
  tracking_not_found: 'এই তথ্য দিয়ে কোনো অর্ডার পাওয়া যায়নি।',
  tracking_rate_limited: 'অনেকবার ভুল চেষ্টা হয়েছে। কিছুক্ষণ পরে আবার চেষ্টা করুন।',
};

/** The message for a key, or the not-found message when the key is unknown. */
export function trackingMessage(key: string): string {
  return TRACKING_MESSAGES[key] ?? TRACKING_MESSAGES.tracking_not_found;
}

/** The message the server's refusal code maps to. */
export function trackingFailureMessage(code: string): string {
  return code === 'rate_limited'
    ? TRACKING_MESSAGES.tracking_rate_limited
    : TRACKING_MESSAGES.tracking_not_found;
}

/** The date of an order, written the way the shop reads it. */
export function trackingPlacedAt(iso: string): string {
  if (!iso) return '';
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleDateString('bn-BD', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
  });
}

/**
 * The zone line of a tracked order.
 *
 * The area and the district stay visible: a guest needs to know where the
 * parcel is going. The street address does not, and it is never in the answer.
 */
export function trackingZoneLine(zoneName: string, district: string, area: string): string {
  const local = [area, district]
    .filter((part) => part && part.trim() !== '')
    .join(', ');
  return [zoneName, local]
    .filter((part) => part && part.trim() !== '')
    .join(' — ');
}
