import type { ReactNode } from 'react';

type Props = {
  title: string;
  message?: string;
  tone?: 'error' | 'info';
  actionLabel?: string;
  onAction?: () => void;
  children?: ReactNode;
};

/** One look for the "something is wrong / nothing here" messages. */
export function StatePanel({ title, message, tone = 'info', actionLabel, onAction, children }: Props) {
  return (
    <div className={'state-panel ' + tone} role={tone === 'error' ? 'alert' : 'status'}>
      <h3>{title}</h3>
      {message && <p>{message}</p>}
      {actionLabel && onAction && (
        <button type="button" className="btn" onClick={onAction}>
          {actionLabel}
        </button>
      )}
      {children}
    </div>
  );
}
