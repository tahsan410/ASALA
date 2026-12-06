// Bangladeshi mobile numbers. Same rules as backend/app/checkout/phone.py: the backend always checks again.
const BENGALI_DIGITS = '০১২৩৪৫৬৭৮৯';

function toAsciiDigits(text: string): string {
  return text.replace(/[০-৯]/g, (d) => String(BENGALI_DIGITS.indexOf(d)));
}

/** "017 1234-5678", "+8801712345678", "০১৭১২৩৪৫৬৭৮" ... -> "+8801712345678", or null when it is not a mobile number. */
export function normalizeBdPhone(raw: string): string | null {
  const text = toAsciiDigits(raw).replace(/[\s\-().]/g, '');
  const international = /^(?:\+|00)?880(1[3-9][0-9]{8})$/.exec(text);
  if (international) return `+880${international[1]}`;
  const national = /^0(1[3-9][0-9]{8})$/.exec(text);
  return national ? `+880${national[1]}` : null;
}

/** +8801712345678 -> +88017•••••678 */
export function maskPhone(phone: string): string {
  if (phone.length < 10) return '•'.repeat(phone.length);
  return phone.slice(0, 6) + '•'.repeat(phone.length - 9) + phone.slice(-3);
}
