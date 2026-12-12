// The admin sign-in page.
//
// Three things are asked for: the e-mail address, the password and the code
// from the authenticator app. The password is never kept in the browser and is
// never written to a log.

import { useState, type FormEvent } from 'react';
import { toApiError } from '../../lib/apiError.ts';

export type AdminLoginValues = { email: string; password: string; totpCode: string };

export type AdminLoginProps = {
  onSubmit: (values: AdminLoginValues) => Promise<void>;
  busy?: boolean;
  error?: string | null;
};

const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function validateAdminLogin(values: AdminLoginValues): string | null {
  if (!EMAIL_PATTERN.test(values.email.trim())) return 'ইমেইল ঠিকানাটি সঠিক নয়।';
  if (values.password.length === 0) return 'পাসওয়ার্ড দিন।';
  if (!/^\d{6}$/.test(values.totpCode.trim())) return 'অথেন্টিকেটর অ্যাপের ৬ সংখ্যার কোড দিন।';
  return null;
}

export function AdminLogin({ onSubmit, busy = false, error = null }: AdminLoginProps) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [totpCode, setTotpCode] = useState('');
  const [localError, setLocalError] = useState<string | null>(null);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const values = { email: email.trim(), password, totpCode: totpCode.trim() };
    const problem = validateAdminLogin(values);
    if (problem) {
      setLocalError(problem);
      return;
    }
    setLocalError(null);
    try {
      await onSubmit(values);
    } catch (cause) {
      const apiError = toApiError(cause);
      setLocalError(apiError.status === 401 ? 'ইমেইল, পাসওয়ার্ড বা কোড সঠিক নয়।' : apiError.message);
    }
  };

  const shown = localError ?? error;

  return (
    <div className="admin-login">
      <form className="admin-login-card" onSubmit={handleSubmit} noValidate>
        <h1 className="admin-title">অ্যাডমিন লগইন</h1>
        <p className="admin-subtitle">শপ পরিচালনার জন্য সাইন ইন করুন।</p>

        <div className="admin-field">
          <label htmlFor="admin-email">ইমেইল</label>
          <input
            id="admin-email"
            name="email"
            type="email"
            autoComplete="username"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            required
          />
        </div>

        <div className="admin-field">
          <label htmlFor="admin-password">পাসওয়ার্ড</label>
          <input
            id="admin-password"
            name="password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
          />
        </div>

        <div className="admin-field">
          <label htmlFor="admin-totp">অথেন্টিকেটর কোড</label>
          <input
            id="admin-totp"
            name="totpCode"
            type="text"
            inputMode="numeric"
            autoComplete="one-time-code"
            maxLength={6}
            pattern="\d{6}"
            value={totpCode}
            onChange={(event) => setTotpCode(event.target.value.replace(/[^\d]/g, ''))}
            required
          />
        </div>

        {shown && (
          <p className="admin-error" role="alert">
            {shown}
          </p>
        )}

        <button className="btn admin-primary" type="submit" disabled={busy}>
          {busy ? 'যাচ্ছে...' : 'সাইন ইন'}
        </button>
      </form>
    </div>
  );
}
