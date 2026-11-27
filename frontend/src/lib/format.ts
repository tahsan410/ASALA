const bn = (n: number) => n.toLocaleString('bn-BD');

/** 350 -> ৳৩৫০ */
export function formatTaka(amount: number): string {
  return '৳' + bn(amount);
}

/** Bengali digits for counts, e.g. 3 -> ৩ */
export function formatCount(n: number): string {
  return bn(n);
}

/** Whole-number discount percent, or 0 when there is no real discount. */
export function discountPercent(price: number, compareAt: number | null): number {
  if (compareAt === null || compareAt <= price || compareAt <= 0) return 0;
  return Math.round(((compareAt - price) / compareAt) * 100);
}
