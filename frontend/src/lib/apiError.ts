export type ApiErrorKind = 'network' | 'timeout' | 'http' | 'parse';

/** Every failure of an API call ends up as one of these, so the screens can show a clear message. */
export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status: number | null;
  /** Stable code of a refusal from the checkout API (for example "insufficient_stock"), when the server sent one. */
  readonly code: string | null;
  /** The JSON body of the refusal (codes, field errors, current prices ...), when the server sent one. */
  readonly details: Record<string, unknown> | null;

  constructor(kind: ApiErrorKind, message: string, status: number | null = null, code: string | null = null, details: Record<string, unknown> | null = null) {
    super(message);
    this.name = 'ApiError';
    this.kind = kind;
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.kind === 'http' && error.status === 404;
}

/**
 * The message the server sent, when it sent one.
 *
 * The backend answers a refusal with `{"detail": "...", "code": "..."}`. The
 * `detail` is short text that is written for the person who is looking at the
 * screen ("This category still holds products. Move them to another category
 * first."), and it never carries personal data, secrets or internal detail.
 *
 * So the server's own words are used as the message, because they say what
 * actually happened. The generic "the server answered 409" says nothing the
 * reader can act on.
 *
 * A `detail` that is not a string is ignored, and a server that says nothing
 * useful falls back to the generic text.
 */
export function serverDetail(body: unknown, fallback: string): string {
  if (typeof body === 'object' && body !== null && !Array.isArray(body)) {
    const detail = (body as Record<string, unknown>).detail;
    if (typeof detail === 'string') {
      const trimmed = detail.trim();
      if (trimmed.length > 0) return trimmed;
    }
  }
  return fallback;
}

export function toApiError(error: unknown): ApiError {
  return error instanceof ApiError ? error : new ApiError('network', 'Unexpected error');
}

/** Short Bangla message for the visitor. Never contains server details. */
export function describeError(error: ApiError): { title: string; message: string } {
  if (error.kind === 'timeout' || error.kind === 'network') {
    return {
      title: 'সংযোগ করা যাচ্ছে না',
      message: 'সার্ভারের সাথে যোগাযোগ করা যায়নি। ইন্টারনেট সংযোগ দেখে আবার চেষ্টা করুন।',
    };
  }
  if (error.kind === 'parse') {
    return { title: 'অপ্রত্যাশিত উত্তর', message: 'সার্ভার থেকে সঠিক তথ্য পাওয়া যায়নি। কিছুক্ষণ পরে আবার চেষ্টা করুন।' };
  }
  if (error.status !== null && error.status >= 500) {
    return { title: 'সার্ভার এখন ব্যস্ত', message: 'সার্ভার সাময়িকভাবে সাড়া দিচ্ছে না। কিছুক্ষণ পরে আবার চেষ্টা করুন।' };
  }
  return { title: 'অনুরোধ সম্পন্ন হয়নি', message: 'অনুরোধটি সম্পন্ন করা যায়নি। আবার চেষ্টা করুন।' };
}
