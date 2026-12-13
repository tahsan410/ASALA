// The staff manager.
//
// Only the designated Owner sees this. The Owner may create an account, change
// the permissions one account holds, and suspend or reactivate an account.
//
// Two rules are built into the screen itself, so the Owner cannot break them
// by accident:
//
// * the `staff.*` permissions are never offered, because only the Owner may
//   hold them and the Owner already has them;
// * the Owner's own row has no permission boxes and no suspend button, because
//   the Owner may not change their own access.
//
// The server refuses both anyway. This is a second line, not the only one.

import { useState } from 'react';
import {
  grantablePermissions,
  type PermissionCatalogue,
  type PermissionDefinition,
} from '../../lib/adminPermissions.ts';
import type { AdminStaffMember } from '../../lib/adminTypes.ts';

export type AdminStaffManagerProps = {
  staff: AdminStaffMember[];
  catalogue: PermissionCatalogue | null;
  busy?: boolean;
  onCreate: (input: { email: string; fullName: string; permissions: string[] }) => Promise<void>;
  onSetPermissions: (staffId: string, permissions: string[]) => Promise<void>;
  onSuspend: (staffId: string, reason: string) => Promise<void>;
  onReactivate: (staffId: string, reason: string) => Promise<void>;
};

/** The codes that are never offered for anybody. */
function isOwnerOnly(code: string): boolean {
  return code.startsWith('staff.') || code === 'settings.manage' || code === 'audit.view';
}

export function AdminStaffManager({
  staff,
  catalogue,
  busy = false,
  onCreate,
  onSetPermissions,
  onSuspend,
  onReactivate,
}: AdminStaffManagerProps) {
  const [email, setEmail] = useState('');
  const [fullName, setFullName] = useState('');
  const [newPermissions, setNewPermissions] = useState<string[]>([]);
  const [drafts, setDrafts] = useState<Record<string, string[]>>({});
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const offerable: PermissionDefinition[] = grantablePermissions(catalogue).filter(
    (permission) => !isOwnerOnly(permission.code),
  );

  const draftFor = (member: AdminStaffMember): string[] =>
    drafts[member.id] ?? member.permissions.filter((code) => !isOwnerOnly(code));

  const setDraft = (member: AdminStaffMember, codes: string[]) => {
    setDrafts((current) => ({ ...current, [member.id]: codes }));
  };

  const toggle = (member: AdminStaffMember, code: string) => {
    const current = draftFor(member);
    const next = current.includes(code) ? current.filter((item) => item !== code) : [...current, code];
    setDraft(member, next);
  };

  const run = async (action: () => Promise<void>, success: string) => {
    setBusyState(true);
    setError(null);
    setMessage(null);
    try {
      await action();
      setMessage(success);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'কাজটি হয়নি।');
    } finally {
      setBusyState(false);
    }
  };

  const [isBusy, setBusyState] = useState(false);
  const disabled = busy || isBusy;

  return (
    <section className="admin-staff">
      <h2 className="admin-section-title">স্টাফ ব্যবস্থাপনা</h2>
      <p className="admin-note">
        শুধু মালিক (Owner) স্টাফ তৈরি করতে, অনুমতি দিতে এবং অ্যাকাউন্ট স্থগিত করতে পারেন।
      </p>

      {error ? <p className="admin-error">{error}</p> : null}
      {message ? <p className="admin-success">{message}</p> : null}

      <form
        className="admin-staff-create"
        onSubmit={(event) => {
          event.preventDefault();
          void run(
            async () => {
              await onCreate({ email: email.trim(), fullName: fullName.trim(), permissions: newPermissions });
              setEmail('');
              setFullName('');
              setNewPermissions([]);
            },
            'নতুন অ্যাকাউন্ট তৈরি হয়েছে। এখন সার্ভারে পাসওয়ার্ড দিতে হবে।',
          );
        }}
      >
        <h3 className="admin-subtitle">নতুন অ্যাকাউন্ট</h3>
        <div className="admin-field">
          <label htmlFor="admin-staff-email">ইমেইল</label>
          <input
            id="admin-staff-email"
            type="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            required
          />
        </div>
        <div className="admin-field">
          <label htmlFor="admin-staff-name">পুরো নাম</label>
          <input
            id="admin-staff-name"
            type="text"
            value={fullName}
            onChange={(event) => setFullName(event.target.value)}
            required
          />
        </div>

        <fieldset className="admin-permission-box">
          <legend>অনুমতি</legend>
          {offerable.length === 0 ? (
            <p className="admin-empty">অনুমতির তালিকা এখনো আসেনি।</p>
          ) : (
            offerable.map((permission) => (
              <label key={permission.code} className="admin-permission">
                <input
                  type="checkbox"
                  checked={newPermissions.includes(permission.code)}
                  onChange={() =>
                    setNewPermissions((current) =>
                      current.includes(permission.code)
                        ? current.filter((code) => code !== permission.code)
                        : [...current, permission.code],
                    )
                  }
                />
                <span>{permission.description || permission.code}</span>
              </label>
            ))
          )}
        </fieldset>

        <button type="submit" className="btn" disabled={disabled}>
          অ্যাকাউন্ট তৈরি করুন
        </button>
      </form>

      <h3 className="admin-subtitle">সব স্টাফ</h3>
      {staff.length === 0 ? (
        <p className="admin-empty">কোনো স্টাফ নেই।</p>
      ) : (
        <ul className="admin-staff-list">
          {staff.map((member) => {
            const isOwner = member.isOwner;
            const draft = draftFor(member);
            const current = member.permissions.filter((code) => !isOwnerOnly(code));
            // The save button is only live when the set really changed.
            const changed =
              draft.length !== current.length ||
              draft.some((code) => !current.includes(code));

            return (
              <li key={member.id} className="admin-staff-row">
                <div className="admin-staff-identity">
                  <strong>{member.fullName || member.email}</strong>
                  <span>{member.email}</span>
                  <span className="admin-badge">
                    {isOwner ? 'Owner' : member.roleCodes.join(', ') || 'staff'}
                  </span>
                  {member.status !== 'active' ? (
                    <span className="admin-badge admin-badge-warn">{member.status}</span>
                  ) : null}
                </div>

                {isOwner ? (
                  <p className="admin-note">মালিকের অ্যাকাউন্টে সব অনুমতি আছে। এটি পরিবর্তন করা যায় না।</p>
                ) : (
                  <>
                    <fieldset className="admin-permission-box">
                      <legend>অনুমতি</legend>
                      {offerable.length === 0 ? (
                        <p className="admin-empty">অনুমতির তালিকা এখনো আসেনি।</p>
                      ) : (
                        offerable.map((permission) => (
                          <label key={permission.code} className="admin-permission">
                            <input
                              type="checkbox"
                              checked={draft.includes(permission.code)}
                              onChange={() => toggle(member, permission.code)}
                            />
                            <span>{permission.description || permission.code}</span>
                          </label>
                        ))
                      )}
                    </fieldset>

                    <div className="admin-staff-actions">
                      <button
                        type="button"
                        className="btn admin-small"
                        disabled={disabled || !changed}
                        onClick={() =>
                          void run(
                            async () => {
                              await onSetPermissions(member.id, draft);
                              setDrafts((current) => {
                                const next = { ...current };
                                delete next[member.id];
                                return next;
                              });
                            },
                            'অনুমতি হালনাগাদ হয়েছে।',
                          )
                        }
                      >
                        অনুমতি সংরক্ষণ করুন
                      </button>

                      {member.status === 'active' ? (
                        <button
                          type="button"
                          className="btn admin-small"
                          disabled={disabled}
                          onClick={() =>
                            void run(
                              async () => {
                                await onSuspend(member.id, 'Owner suspended this account');
                              },
                              'অ্যাকাউন্ট স্থগিত করা হয়েছে।',
                            )
                          }
                        >
                          স্থগিত করুন
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="btn admin-small"
                          disabled={disabled}
                          onClick={() =>
                            void run(
                              async () => {
                                await onReactivate(member.id, 'Owner reactivated this account');
                              },
                              'অ্যাকাউন্ট আবার চালু করা হয়েছে।',
                            )
                          }
                        >
                          আবার চালু করুন
                        </button>
                      )}
                    </div>
                  </>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
