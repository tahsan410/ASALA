// The category manager.
//
// It lists every category, including the archived ones, and lets one be
// created, edited, shown, hidden or archived.
//
// The rules the UI follows:
// * the list shows the ARCHIVED categories too. An admin must always be able
//   to find a category again, so an archived one is never hidden;
// * an archived category is archived for good: the editor is closed and there
//   is no way to bring it back from here;
// * the lifecycle is never a field in the editor. Activation, deactivation
//   and archiving each have their own button, so an ordinary edit can never
//   bring an archived category back by accident;
// * the number of products is shown, because a category that still holds
//   products cannot be archived and the admin should see that before trying;
// * the slug is optional on the way in. The server derives it from the name,
//   and it makes a unique one when it has to.
//
// The categories here are the flat list. `parentId` is part of the shape, but
// this screen does not build a tree.

import { useCallback, useEffect, useState } from 'react';
import { toApiError } from '../../lib/apiError.ts';
import type { AdminCategory } from '../../lib/adminCategoryTypes.ts';

export type CategoryManagerProps = {
  categories: AdminCategory[];
  loading?: boolean;
  error?: string | null;
  /** True when the staff member may look at the categories. */
  canView: boolean;
  /** True when the staff member may create, change, or archive one. */
  canManage: boolean;
  onRefresh: () => void;
  onCreate: (input: {
    nameBn: string;
    nameEn: string | null;
    slug: string | null;
    sortOrder: number;
  }) => Promise<void>;
  onUpdate: (
    categoryId: string,
    input: { nameBn?: string; nameEn?: string | null; slug?: string | null; sortOrder?: number },
  ) => Promise<void>;
  onActivate: (categoryId: string) => Promise<void>;
  onDeactivate: (categoryId: string) => Promise<void>;
  onArchive: (categoryId: string) => Promise<void>;
};

type NewCategoryForm = {
  nameBn: string;
  nameEn: string;
  slug: string;
  sortOrder: string;
};

const EMPTY_FORM: NewCategoryForm = {
  nameBn: '',
  nameEn: '',
  slug: '',
  sortOrder: '0',
};

/**
 * The label of a category's state.
 *
 * An archived category is not active and not editable; a category that is
 * hidden is still there and can be shown again.
 */
export function categoryStateLabel(category: AdminCategory): string {
  if (category.isArchived) return 'আর্কাইভ';
  return category.isActive ? 'সক্রিয়' : 'নিষ্ক্রিয়';
}

/** The class for the state badge of a category. */
export function categoryStateClass(category: AdminCategory): string {
  if (category.isArchived) return 'admin-product-state is-archived';
  if (category.isActive) return 'admin-product-state is-public';
  return 'admin-product-state';
}

/**
 * Whether the slug field of the create form is worth showing.
 *
 * A Bangla-only name holds no Latin letters, so it cannot become a web
 * address on its own: in that case the slug has to be typed.
 */
export function slugIsRequired(nameBn: string, nameEn: string): boolean {
  const latin = `${nameBn} ${nameEn}`.match(/[A-Za-z]/);
  return latin === null;
}

export function CategoryManager({
  categories,
  loading = false,
  error = null,
  canView,
  canManage,
  onRefresh,
  onCreate,
  onUpdate,
  onActivate,
  onDeactivate,
  onArchive,
}: CategoryManagerProps) {
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState<NewCategoryForm>(EMPTY_FORM);
  const [openId, setOpenId] = useState<string | null>(null);
  const [edit, setEdit] = useState<NewCategoryForm>(EMPTY_FORM);
  const [working, setWorking] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  const open = categories.find((category) => category.id === openId) ?? null;

  const beginEdit = useCallback((category: AdminCategory) => {
    setOpenId(category.id);
    setEdit({
      nameBn: category.nameBn,
      nameEn: category.nameEn ?? '',
      slug: category.slug,
      sortOrder: String(category.sortOrder),
    });
    setProblem(null);
  }, []);

  // When the selected category changes underneath us (a reload, or an
  // archive), the editor follows it instead of drifting.
  useEffect(() => {
    if (!open) return;
    if (open.isArchived) {
      setOpenId(null);
      return;
    }
    setEdit((current) =>
      current.nameBn === open.nameBn && current.slug === open.slug
        ? current
        : {
            nameBn: open.nameBn,
            nameEn: open.nameEn ?? '',
            slug: open.slug,
            sortOrder: String(open.sortOrder),
          },
    );
  }, [open]);

  const run = useCallback(
    async (key: string, action: () => Promise<void>) => {
      setWorking(key);
      setProblem(null);
      try {
        await action();
      } catch (cause) {
        setProblem(toApiError(cause).message);
      } finally {
        setWorking(null);
      }
    },
    [],
  );

  if (!canView) {
    return <p className="admin-empty">ক্যাটাগরি দেখার অনুমতি নেই।</p>;
  }

  return (
    <div className="admin-product-manager">
      <aside className="admin-product-list">
        <h2 className="admin-section-title">ক্যাটাগরি</h2>
        <p className="admin-hint">
          মোট {categories.length}টি। আর্কাইভ করা ক্যাটাগরিও এখানে থাকে, যাতে সেটি
          আবার খুঁজে পাওয়া যায়।
        </p>

        <div className="admin-field admin-inline-actions">
          <button type="button" className="btn admin-small" onClick={onRefresh} disabled={loading}>
            {loading ? 'লোড হচ্ছে...' : 'তালিকা নতুন করে নিন'}
          </button>
          {canManage && (
            <button
              type="button"
              className="btn admin-small"
              onClick={() => {
                setCreating((value) => !value);
                setProblem(null);
              }}
            >
              {creating ? 'বাতিল' : 'নতুন ক্যাটাগরি'}
            </button>
          )}
        </div>

        {creating && canManage ? (
          <form
            className="admin-new-product"
            onSubmit={(event) => {
              event.preventDefault();
              void run('create', async () => {
                await onCreate({
                  nameBn: form.nameBn.trim(),
                  nameEn: form.nameEn.trim() || null,
                  slug: form.slug.trim() || null,
                  sortOrder: Number(form.sortOrder) || 0,
                });
                setForm(EMPTY_FORM);
                setCreating(false);
              });
            }}
          >
            <h3>নতুন ক্যাটাগরি</h3>
            <div className="admin-field">
              <label htmlFor="admin-cat-name-bn">নাম (বাংলা)</label>
              <input
                id="admin-cat-name-bn"
                type="text"
                value={form.nameBn}
                onChange={(event) => setForm({ ...form, nameBn: event.target.value })}
                required
              />
            </div>
            <div className="admin-field">
              <label htmlFor="admin-cat-name-en">নাম (ইংরেজি)</label>
              <input
                id="admin-cat-name-en"
                type="text"
                value={form.nameEn}
                onChange={(event) => setForm({ ...form, nameEn: event.target.value })}
              />
            </div>
            <div className="admin-field">
              <label htmlFor="admin-cat-slug">
                ওয়েব ঠিকানা (slug){slugIsRequired(form.nameBn, form.nameEn) ? ' — আবশ্যক' : ' — খালি রাখলেই হবে'}
              </label>
              <input
                id="admin-cat-slug"
                type="text"
                value={form.slug}
                onChange={(event) => setForm({ ...form, slug: event.target.value })}
                required={slugIsRequired(form.nameBn, form.nameEn)}
              />
            </div>
            <div className="admin-field">
              <label htmlFor="admin-cat-sort">ক্রম</label>
              <input
                id="admin-cat-sort"
                type="number"
                value={form.sortOrder}
                onChange={(event) => setForm({ ...form, sortOrder: event.target.value })}
              />
            </div>
            <button type="submit" className="btn" disabled={working !== null}>
              {working === 'create' ? 'তৈরি হচ্ছে...' : 'তৈরি করুন'}
            </button>
          </form>
        ) : null}

        {error ? <p className="admin-error">{error}</p> : null}
        {problem ? <p className="admin-error">{problem}</p> : null}

        <ul>
          {categories.map((category) => (
            <li key={category.id}>
              <button
                type="button"
                className={
                  'admin-product-button' + (category.id === openId ? ' is-selected' : '')
                }
                onClick={() => {
                  if (category.id === openId) {
                    setOpenId(null);
                  } else {
                    beginEdit(category);
                  }
                }}
                disabled={category.isArchived}
              >
                <span className="admin-product-name">{category.nameBn}</span>
                <span className={categoryStateClass(category)}>
                  {categoryStateLabel(category)}
                </span>
                <span className="admin-product-meta">
                  {category.nameEn || category.slug} · {category.productCount}টি পণ্য
                </span>
              </button>
            </li>
          ))}
        </ul>
        {categories.length === 0 && !loading ? (
          <p className="admin-empty">এখনো কোনো ক্যাটাগরি নেই।</p>
        ) : null}
      </aside>

      <section className="admin-editor">
        {!open ? (
          <p className="admin-empty">বাঁ পাশ থেকে একটি ক্যাটাগরি বেছে নিন।</p>
        ) : (
          <>
            <div className="admin-editor-head">
              <div>
                <h2>{open.nameBn}</h2>
                <p className="admin-product-slug">{open.slug}</p>
              </div>
              <span className={categoryStateClass(open)}>{categoryStateLabel(open)}</span>
            </div>

            <div className="admin-editor-section">
              <h3>তথ্য</h3>
              <div className="admin-field">
                <label htmlFor="admin-cat-edit-name-bn">নাম (বাংলা)</label>
                <input
                  id="admin-cat-edit-name-bn"
                  type="text"
                  value={edit.nameBn}
                  onChange={(event) => setEdit({ ...edit, nameBn: event.target.value })}
                  disabled={!canManage}
                />
              </div>
              <div className="admin-field">
                <label htmlFor="admin-cat-edit-name-en">নাম (ইংরেজি)</label>
                <input
                  id="admin-cat-edit-name-en"
                  type="text"
                  value={edit.nameEn}
                  onChange={(event) => setEdit({ ...edit, nameEn: event.target.value })}
                  disabled={!canManage}
                />
              </div>
              <div className="admin-field">
                <label htmlFor="admin-cat-edit-slug">ওয়েব ঠিকানা (slug)</label>
                <input
                  id="admin-cat-edit-slug"
                  type="text"
                  value={edit.slug}
                  onChange={(event) => setEdit({ ...edit, slug: event.target.value })}
                  disabled={!canManage}
                />
              </div>
              <div className="admin-field">
                <label htmlFor="admin-cat-edit-sort">ক্রম</label>
                <input
                  id="admin-cat-edit-sort"
                  type="number"
                  value={edit.sortOrder}
                  onChange={(event) => setEdit({ ...edit, sortOrder: event.target.value })}
                  disabled={!canManage}
                />
              </div>
              {canManage ? (
                <button
                  type="button"
                  className="btn"
                  disabled={working !== null}
                  onClick={() =>
                    void run('save', async () => {
                      await onUpdate(open.id, {
                        nameBn: edit.nameBn.trim(),
                        nameEn: edit.nameEn.trim() || null,
                        slug: edit.slug.trim() || null,
                        sortOrder: Number(edit.sortOrder) || 0,
                      });
                    })
                  }
                >
                  {working === 'save' ? 'সংরক্ষণ হচ্ছে...' : 'সংরক্ষণ করুন'}
                </button>
              ) : null}
            </div>

            {canManage ? (
              <div className="admin-editor-section">
                <h3>অবস্থা</h3>
                <p className="admin-note-hint">
                  স্টক থাকা ক্যাটাগরি আর্কাইভ করা যায় না: আগে পণ্যগুলো অন্য
                  ক্যাটাগরিতে সরান।
                </p>
                <div className="admin-action-row">
                  {open.isActive ? (
                    <button
                      type="button"
                      className="btn admin-small"
                      disabled={working !== null}
                      onClick={() =>
                        void run('deactivate', () => onDeactivate(open.id))
                      }
                    >
                      {working === 'deactivate' ? 'চলছে...' : 'নিষ্ক্রিয় করুন'}
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="btn admin-small"
                      disabled={working !== null}
                      onClick={() => void run('activate', () => onActivate(open.id))}
                    >
                      {working === 'activate' ? 'চলছে...' : 'সক্রিয় করুন'}
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn admin-small admin-danger"
                    disabled={working !== null || open.productCount > 0}
                    onClick={() => void run('archive', () => onArchive(open.id))}
                  >
                    {working === 'archive' ? 'চলছে...' : 'আর্কাইভ করুন'}
                  </button>
                </div>
                {open.productCount > 0 ? (
                  <p className="admin-hint">
                    এই ক্যাটাগরিতে {open.productCount}টি পণ্য আছে, তাই আর্কাইভ করা
                    যাবে না।
                  </p>
                ) : null}
              </div>
            ) : null}
          </>
        )}
      </section>
    </div>
  );
}