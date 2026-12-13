// The product manager.
//
// It shows every product in every state, lets one be edited, and puts the
// lifecycle and the stock in the hands of the staff member.
//
// The rules the UI follows:
// * a draft product is a draft until it is activated, and the button says so;
// * an archived product is archived for good, so the editor is closed and
//   there is no way to bring it back from here;
// * the stock is never typed in. The staff member says how much moves and
//   which way, with a reason, and the server works out the lots;
// * the categories are a read-only list. This screen does not manage them.

import { useCallback, useEffect, useState } from 'react';
import { toApiError } from '../../lib/apiError.ts';
import {
  productLabel,
  productStateLabel,
  type AdminCategoryOption,
  type AdminProduct,
  type AdminProductListItem,
} from '../../lib/adminProductTypes.ts';
import {
  listItemLabel,
  PRODUCT_STATE_LABELS,
  stateLabel,
  type ProductState,
} from './productManagerRules.ts';
import { AdminImageManager } from './AdminImageManager.tsx';
import type { AdminImage } from '../../lib/adminTypes.ts';

export type ProductManagerProps = {
  products: AdminProductListItem[];
  total: number;
  categories: AdminCategoryOption[];
  /** The product that is open in the editor. `null` means none is open. */
  selected: AdminProduct | null;
  loading?: boolean;
  /** True when the staff member may look at products. */
  canView: boolean;
  canCreate: boolean;
  canUpdate: boolean;
  canArchive: boolean;
  canAdjustStock: boolean;
  /** The media permissions, which are separate from the product ones. */
  canViewImages: boolean;
  canUploadImages: boolean;
  canUpdateImages: boolean;
  canDeleteImages: boolean;
  onSearch: (search: string) => void;
  onRefresh: () => void;
  onSelect: (productId: string) => void;
  onCreate: (input: {
    nameBn: string;
    nameEn: string | null;
    categoryId: string;
    shortDescription: string | null;
    description: string | null;
    ingredients: string | null;
    usageInstructions: string | null;
    isFeatured: boolean;
  }) => Promise<void>;
  onUpdate: (
    productId: string,
    input: {
      nameBn?: string;
      nameEn?: string | null;
      categoryId?: string;
      shortDescription?: string | null;
      description?: string | null;
      ingredients?: string | null;
      usageInstructions?: string | null;
      isFeatured?: boolean;
    },
  ) => Promise<void>;
  onActivate: (productId: string) => Promise<void>;
  onDeactivate: (productId: string) => Promise<void>;
  onArchive: (productId: string) => Promise<void>;
  onCreateVariant: (
    productId: string,
    input: { sku: string; label: string; netWeightG: number; price: string; compareAtPrice: string | null },
  ) => Promise<void>;
  onUpdateVariant: (
    productId: string,
    variantId: string,
    input: { sku?: string; label?: string; netWeightG?: number; price?: string; compareAtPrice?: string | null },
  ) => Promise<void>;
  onArchiveVariant: (productId: string, variantId: string) => Promise<void>;
  onAdjustStock: (
    productId: string,
    variantId: string,
    input: { quantityDelta: number; direction: 'in' | 'out'; reason: string },
  ) => Promise<void>;
  /** The pictures of the open product. */
  images: AdminImage[];
  imagesLoading?: boolean;
  onUploadImage: (productId: string, file: File, altText: string | null) => Promise<void>;
  onUpdateImage: (
    productId: string,
    imageId: string,
    change: { altText?: string | null; sortOrder?: number; isPrimary?: boolean },
  ) => Promise<void>;
  onDeleteImage: (productId: string, imageId: string) => Promise<void>;
};

const STATE_LABELS = PRODUCT_STATE_LABELS;

export function ProductManager({
  products,
  total,
  categories,
  selected,
  loading = false,
  canView,
  canCreate,
  canUpdate,
  canArchive,
  canAdjustStock,
  canViewImages,
  canUploadImages,
  canUpdateImages,
  canDeleteImages,
  onSearch,
  onRefresh,
  onSelect,
  onCreate,
  onUpdate,
  onActivate,
  onDeactivate,
  onArchive,
  onCreateVariant,
  onUpdateVariant,
  onArchiveVariant,
  onAdjustStock,
  images,
  imagesLoading = false,
  onUploadImage,
  onUpdateImage,
  onDeleteImage,
}: ProductManagerProps) {
  const [search, setSearch] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const [working, setWorking] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const run = useCallback(async (key: string, action: () => Promise<void>) => {
    setWorking(key);
    setProblem(null);
    try {
      await action();
    } catch (cause) {
      const apiError = toApiError(cause);
      setProblem(apiError.status === 403 ? 'এই অ্যাকাউন্টের অনুমতি নেই।' : apiError.message);
    } finally {
      setWorking(null);
    }
  }, []);

  const submitSearch = useCallback(
    (value: string) => {
      setSearch(value);
      onSearch(value);
    },
    [onSearch],
  );

  if (!canView) {
    return <p className="admin-empty">পণ্য দেখার অনুমতি নেই।</p>;
  }

  return (
    <div className="admin-product-manager">
      <aside className="admin-product-list">
        <div className="admin-field">
          <label htmlFor="admin-pm-search">পণ্য খুঁজুন</label>
          <input
            id="admin-pm-search"
            type="search"
            value={search}
            onChange={(event) => submitSearch(event.target.value)}
            placeholder="নাম, স্লাগ বা SKU"
          />
        </div>

        <div className="admin-field admin-inline-actions">
          <button type="button" className="btn admin-small" onClick={onRefresh} disabled={loading}>
            {loading ? 'আনা হচ্ছে...' : 'তালিকা নতুন করুন'}
          </button>
          {canCreate && (
            <button
              type="button"
              className="btn admin-small"
              onClick={() => {
                setCreating((value) => !value);
                setProblem(null);
              }}
            >
              {creating ? 'বাতিল' : 'নতুন পণ্য'}
            </button>
          )}
        </div>

        {creating && canCreate ? (
          <NewProductForm
            categories={categories}
            busy={working !== null}
            onCancel={() => setCreating(false)}
            onSubmit={async (input) => {
              await run('create', async () => {
                await onCreate(input);
                setCreating(false);
              });
            }}
          />
        ) : null}

        {problem && (
          <p className="admin-error" role="alert">
            {problem}
          </p>
        )}

        {products.length === 0 ? (
          <p className="admin-empty">কোনো পণ্য পাওয়া যায়নি।</p>
        ) : (
          <ul>
            {products.map((item) => {
              const state = productStateLabel(item);
              return (
                <li key={item.id}>
                  <button
                    type="button"
                    className={'admin-product-button' + (selected?.id === item.id ? ' is-selected' : '')}
                    aria-current={selected?.id === item.id}
                    onClick={() => onSelect(item.id)}
                  >
                    <span className="admin-product-name">{listItemLabel(item)}</span>
                    <span className="admin-product-slug">{item.slug}</span>
                    <span className={'admin-product-state is-' + state}>{STATE_LABELS[state]}</span>
                    <span className="admin-product-meta">
                      {item.activeVariantCount}/{item.variantCount} ভ্যারিয়েন্ট · মজুদ {item.totalStock}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}

        <p className="admin-empty">মোট {total}টি পণ্য</p>
      </aside>

      <section className="admin-product-detail">
        {selected === null ? (
          <p className="admin-empty">সম্পাদনা করতে একটি পণ্য বেছে নিন।</p>
        ) : (
          <ProductEditor
            product={selected}
            categories={categories}
            canUpdate={canUpdate}
            canArchive={canArchive}
            canAdjustStock={canAdjustStock}
            canViewImages={canViewImages}
            canUploadImages={canUploadImages}
            canUpdateImages={canUpdateImages}
            canDeleteImages={canDeleteImages}
            images={images}
            imagesLoading={imagesLoading}
            working={working}
            onUpdate={(input) => run('update', () => onUpdate(selected.id, input))}
            onActivate={() => run('activate', () => onActivate(selected.id))}
            onDeactivate={() => run('deactivate', () => onDeactivate(selected.id))}
            onArchive={() => run('archive', () => onArchive(selected.id))}
            onCreateVariant={(input) => run('create-variant', () => onCreateVariant(selected.id, input))}
            onUpdateVariant={(variantId, input) =>
              run(`variant-${variantId}`, () => onUpdateVariant(selected.id, variantId, input))
            }
            onArchiveVariant={(variantId) => run(`archive-variant-${variantId}`, () => onArchiveVariant(selected.id, variantId))}
            onAdjustStock={(variantId, input) =>
              run(`stock-${variantId}`, () => onAdjustStock(selected.id, variantId, input))
            }
            onUploadImage={(file, altText) => run('upload-image', () => onUploadImage(selected.id, file, altText))}
            onUpdateImage={(imageId, change) =>
              run(`image-${imageId}`, () => onUpdateImage(selected.id, imageId, change))
            }
            onDeleteImage={(imageId) => run(`delete-image-${imageId}`, () => onDeleteImage(selected.id, imageId))}
          />
        )}
      </section>
    </div>
  );
}

type NewProductInput = {
  nameBn: string;
  nameEn: string | null;
  categoryId: string;
  shortDescription: string | null;
  description: string | null;
  ingredients: string | null;
  usageInstructions: string | null;
  isFeatured: boolean;
};

function NewProductForm({
  categories,
  busy,
  onCancel,
  onSubmit,
}: {
  categories: AdminCategoryOption[];
  busy: boolean;
  onCancel: () => void;
  onSubmit: (input: NewProductInput) => Promise<void>;
}) {
  const [nameBn, setNameBn] = useState('');
  const [nameEn, setNameEn] = useState('');
  const [categoryId, setCategoryId] = useState(categories[0]?.id ?? '');
  const [shortDescription, setShortDescription] = useState('');

  const usable = categories.length > 0;

  return (
    <form
      className="admin-new-product"
      onSubmit={(event) => {
        event.preventDefault();
        if (nameBn.trim() === '' || categoryId === '') return;
        void onSubmit({
          nameBn: nameBn.trim(),
          nameEn: nameEn.trim() === '' ? null : nameEn.trim(),
          categoryId,
          shortDescription: shortDescription.trim() === '' ? null : shortDescription.trim(),
          description: null,
          ingredients: null,
          usageInstructions: null,
          isFeatured: false,
        });
      }}
    >
      <h3>নতুন পণ্য</h3>

      {!usable && <p className="admin-empty">আগে একটি ক্যাটাগরি থাকতে হবে।</p>}

      <div className="admin-field">
        <label htmlFor="admin-np-name-bn">নাম (বাংলা)</label>
        <input
          id="admin-np-name-bn"
          type="text"
          required
          maxLength={255}
          value={nameBn}
          onChange={(event) => setNameBn(event.target.value)}
        />
      </div>

      <div className="admin-field">
        <label htmlFor="admin-np-name-en">নাম (ইংরেজি)</label>
        <input
          id="admin-np-name-en"
          type="text"
          maxLength={255}
          value={nameEn}
          onChange={(event) => setNameEn(event.target.value)}
        />
      </div>

      <div className="admin-field">
        <label htmlFor="admin-np-category">ক্যাটাগরি</label>
        <select
          id="admin-np-category"
          value={categoryId}
          required
          onChange={(event) => setCategoryId(event.target.value)}
        >
          {categories.map((category) => (
            <option key={category.id} value={category.id}>
              {category.nameBn.trim() || category.nameEn?.trim() || category.slug}
            </option>
          ))}
        </select>
      </div>

      <div className="admin-field">
        <label htmlFor="admin-np-short">সংক্ষিপ্ত বিবরণ</label>
        <input
          id="admin-np-short"
          type="text"
          maxLength={500}
          value={shortDescription}
          onChange={(event) => setShortDescription(event.target.value)}
        />
      </div>

      <div className="admin-inline-actions">
        <button type="submit" className="btn" disabled={busy || !usable}>
          তৈরি করুন
        </button>
        <button type="button" className="btn admin-small" onClick={onCancel} disabled={busy}>
          বাতিল
        </button>
      </div>
    </form>
  );
}

type EditorInput = {
  nameBn?: string;
  nameEn?: string | null;
  categoryId?: string;
  shortDescription?: string | null;
  description?: string | null;
  ingredients?: string | null;
  usageInstructions?: string | null;
  isFeatured?: boolean;
};

function ProductEditor({
  product,
  categories,
  canUpdate,
  canArchive,
  canAdjustStock,
  canViewImages,
  canUploadImages,
  canUpdateImages,
  canDeleteImages,
  images,
  imagesLoading,
  working,
  onUpdate,
  onActivate,
  onDeactivate,
  onArchive,
  onCreateVariant,
  onUpdateVariant,
  onArchiveVariant,
  onAdjustStock,
  onUploadImage,
  onUpdateImage,
  onDeleteImage,
}: {
  product: AdminProduct;
  categories: AdminCategoryOption[];
  canUpdate: boolean;
  canArchive: boolean;
  canAdjustStock: boolean;
  canViewImages: boolean;
  canUploadImages: boolean;
  canUpdateImages: boolean;
  canDeleteImages: boolean;
  images: AdminImage[];
  imagesLoading: boolean;
  working: string | null;
  onUpdate: (input: EditorInput) => Promise<void>;
  onActivate: () => Promise<void>;
  onDeactivate: () => Promise<void>;
  onArchive: () => Promise<void>;
  onCreateVariant: (input: {
    sku: string;
    label: string;
    netWeightG: number;
    price: string;
    compareAtPrice: string | null;
  }) => Promise<void>;
  onUpdateVariant: (
    variantId: string,
    input: { sku?: string; label?: string; netWeightG?: number; price?: string; compareAtPrice?: string | null },
  ) => Promise<void>;
  onArchiveVariant: (variantId: string) => Promise<void>;
  onAdjustStock: (variantId: string, input: { quantityDelta: number; direction: 'in' | 'out'; reason: string }) => Promise<void>;
  onUploadImage: (file: File, altText: string | null) => Promise<void>;
  onUpdateImage: (
    imageId: string,
    change: { altText?: string | null; sortOrder?: number; isPrimary?: boolean },
  ) => Promise<void>;
  onDeleteImage: (imageId: string) => Promise<void>;
}) {
  const [nameBn, setNameBn] = useState(product.nameBn);
  const [nameEn, setNameEn] = useState(product.nameEn ?? '');
  const [categoryId, setCategoryId] = useState(product.categoryId);
  const [shortDescription, setShortDescription] = useState(product.shortDescription ?? '');
  const [description, setDescription] = useState(product.description ?? '');
  const [ingredients, setIngredients] = useState(product.ingredients ?? '');
  const [usageInstructions, setUsageInstructions] = useState(product.usageInstructions ?? '');
  const [isFeatured, setIsFeatured] = useState(product.isFeatured);

  // A new product in the editor starts with the values it has on the server.
  useEffect(() => {
    setNameBn(product.nameBn);
    setNameEn(product.nameEn ?? '');
    setCategoryId(product.categoryId);
    setShortDescription(product.shortDescription ?? '');
    setDescription(product.description ?? '');
    setIngredients(product.ingredients ?? '');
    setUsageInstructions(product.usageInstructions ?? '');
    setIsFeatured(product.isFeatured);
  }, [product]);

  const state = productStateLabel(product);
  const archived = product.isArchived;
  const busy = working !== null;

  const dirty =
    nameBn !== product.nameBn ||
    nameEn !== (product.nameEn ?? '') ||
    categoryId !== product.categoryId ||
    shortDescription !== (product.shortDescription ?? '') ||
    description !== (product.description ?? '') ||
    ingredients !== (product.ingredients ?? '') ||
    usageInstructions !== (product.usageInstructions ?? '') ||
    isFeatured !== product.isFeatured;

  const save = async () => {
    await onUpdate({
      nameBn: nameBn.trim(),
      nameEn: nameEn.trim() === '' ? null : nameEn.trim(),
      categoryId,
      shortDescription: shortDescription.trim() === '' ? null : shortDescription.trim(),
      description: description.trim() === '' ? null : description.trim(),
      ingredients: ingredients.trim() === '' ? null : ingredients.trim(),
      usageInstructions: usageInstructions.trim() === '' ? null : usageInstructions.trim(),
      isFeatured,
    });
  };

  return (
    <div className="admin-editor">
      <header className="admin-editor-head">
        <div>
          <h2>{productLabel(product)}</h2>
          <p className="admin-product-slug">{product.slug}</p>
        </div>
        <span className={'admin-product-state is-' + state}>{STATE_LABELS[state]}</span>
      </header>

      {archived ? (
        <p className="admin-notice">
          এই পণ্যটি আর্কাইভ করা হয়েছে। আর্কাইভ পণ্য বিক্রির জন্য দোকানে দেখা যায় না এবং সাধারণভাবে সম্পাদনা করা যায় না।
        </p>
      ) : null}

      {!product.isPublic && !archived ? (
        <p className="admin-notice">এই পণ্যটি এখনো দোকানে দেখা যাচ্ছে না।</p>
      ) : null}

      <section className="admin-editor-section">
        <h3>পণ্যের তথ্য</h3>

        <div className="admin-field">
          <label htmlFor="admin-ed-name-bn">নাম (বাংলা)</label>
          <input
            id="admin-ed-name-bn"
            type="text"
            maxLength={255}
            value={nameBn}
            disabled={archived || !canUpdate}
            onChange={(event) => setNameBn(event.target.value)}
          />
        </div>

        <div className="admin-field">
          <label htmlFor="admin-ed-name-en">নাম (ইংরেজি)</label>
          <input
            id="admin-ed-name-en"
            type="text"
            maxLength={255}
            value={nameEn}
            disabled={archived || !canUpdate}
            onChange={(event) => setNameEn(event.target.value)}
          />
        </div>

        <div className="admin-field">
          <label htmlFor="admin-ed-category">ক্যাটাগরি</label>
          <select
            id="admin-ed-category"
            value={categoryId}
            disabled={archived || !canUpdate}
            onChange={(event) => setCategoryId(event.target.value)}
          >
            {categories.map((category) => (
              <option key={category.id} value={category.id}>
                {category.nameBn.trim() || category.nameEn?.trim() || category.slug}
              </option>
            ))}
          </select>
        </div>

        <div className="admin-field">
          <label htmlFor="admin-ed-short">সংক্ষিপ্ত বিবরণ</label>
          <input
            id="admin-ed-short"
            type="text"
            maxLength={500}
            value={shortDescription}
            disabled={archived || !canUpdate}
            onChange={(event) => setShortDescription(event.target.value)}
          />
        </div>

        <div className="admin-field">
          <label htmlFor="admin-ed-description">বিবরণ</label>
          <textarea
            id="admin-ed-description"
            rows={4}
            maxLength={5000}
            value={description}
            disabled={archived || !canUpdate}
            onChange={(event) => setDescription(event.target.value)}
          />
        </div>

        <div className="admin-field">
          <label htmlFor="admin-ed-ingredients">উপাদান</label>
          <textarea
            id="admin-ed-ingredients"
            rows={3}
            maxLength={5000}
            value={ingredients}
            disabled={archived || !canUpdate}
            onChange={(event) => setIngredients(event.target.value)}
          />
        </div>

        <div className="admin-field">
          <label htmlFor="admin-ed-usage">ব্যবহারের নিয়ম</label>
          <textarea
            id="admin-ed-usage"
            rows={3}
            maxLength={5000}
            value={usageInstructions}
            disabled={archived || !canUpdate}
            onChange={(event) => setUsageInstructions(event.target.value)}
          />
        </div>

        <label className="admin-checkbox">
          <input
            type="checkbox"
            checked={isFeatured}
            disabled={archived || !canUpdate}
            onChange={(event) => setIsFeatured(event.target.checked)}
          />
          ফিচার্ড পণ্য
        </label>

        {canUpdate && !archived ? (
          <div className="admin-inline-actions">
            <button type="button" className="btn" onClick={() => void save()} disabled={busy || !dirty}>
              সংরক্ষণ
            </button>
            {dirty && <span className="admin-hint">অসংরক্ষিত পরিবর্তন আছে</span>}
          </div>
        ) : null}
      </section>

      <section className="admin-editor-section">
        <h3>অবস্থা</h3>
        <div className="admin-inline-actions">
          {!archived && product.isActive ? (
            <button type="button" className="btn" onClick={() => void onDeactivate()} disabled={busy || !canUpdate}>
              ডিজঅ্যাক্টিভ করুন
            </button>
          ) : null}
          {!archived && !product.isActive ? (
            <button type="button" className="btn" onClick={() => void onActivate()} disabled={busy || !canUpdate}>
              অ্যাক্টিভ করুন
            </button>
          ) : null}
          {!archived && canArchive ? (
            <button
              type="button"
              className="btn admin-danger"
              onClick={() => {
                if (!window.confirm('এই পণ্যটি আর্কাইভ করবেন? এটি আর ফেরানো যাবে না।')) return;
                void onArchive();
              }}
              disabled={busy}
            >
              আর্কাইভ করুন
            </button>
          ) : null}
        </div>
      </section>

      <section className="admin-editor-section">
        <h3>ভ্যারিয়েন্ট</h3>
        {product.variants.length === 0 ? (
          <p className="admin-empty">এই পণ্যের এখনো কোনো ভ্যারিয়েন্ট নেই।</p>
        ) : (
          <ul className="admin-variant-list">
            {product.variants.map((variant) => (
              <VariantRow
                key={variant.id}
                variant={variant}
                archived={archived}
                canUpdate={canUpdate}
                canArchive={canArchive}
                canAdjustStock={canAdjustStock}
                busy={busy}
                onUpdate={(input) => onUpdateVariant(variant.id, input)}
                onArchive={() => onArchiveVariant(variant.id)}
                onAdjustStock={(input) => onAdjustStock(variant.id, input)}
              />
            ))}
          </ul>
        )}

        {!archived && canUpdate ? (
          <NewVariantForm
            busy={busy}
            onSubmit={async (input) => {
              await onCreateVariant(input);
            }}
          />
        ) : null}
      </section>

      <section className="admin-editor-section">
        <h3>ছবি</h3>
        {!canViewImages ? (
          <p className="admin-empty">ছবি দেখার অনুমতি নেই।</p>
        ) : imagesLoading ? (
          <p className="admin-empty">ছবি আনা হচ্ছে...</p>
        ) : (
          <AdminImageManager
            productId={product.id}
            images={images}
            readonly={archived || (!canUploadImages && !canUpdateImages && !canDeleteImages)}
            canUpload={canUploadImages}
            canUpdate={canUpdateImages}
            canDelete={canDeleteImages}
            busy={busy}
            onUpload={(file, altText) => onUploadImage(file, altText)}
            onUpdate={(imageId, change) => onUpdateImage(imageId, change)}
            onDelete={(imageId) => onDeleteImage(imageId)}
          />
        )}
        {!canUploadImages && canViewImages ? (
          <p className="admin-hint">ছবি আপলোডের অনুমতি নেই।</p>
        ) : null}
      </section>
    </div>
  );
}

function VariantRow({
  variant,
  archived,
  canUpdate,
  canArchive,
  canAdjustStock,
  busy,
  onUpdate,
  onArchive,
  onAdjustStock,
}: {
  variant: AdminProduct['variants'][number];
  archived: boolean;
  canUpdate: boolean;
  canArchive: boolean;
  canAdjustStock: boolean;
  busy: boolean;
  onUpdate: (input: { sku?: string; label?: string; netWeightG?: number; price?: string; compareAtPrice?: string | null }) => Promise<void>;
  onArchive: () => Promise<void>;
  onAdjustStock: (input: { quantityDelta: number; direction: 'in' | 'out'; reason: string }) => Promise<void>;
}) {
  const [sku, setSku] = useState(variant.sku);
  const [label, setLabel] = useState(variant.label);
  const [netWeightG, setNetWeightG] = useState(String(variant.netWeightG));
  const [price, setPrice] = useState(variant.price.toFixed(2));
  const [compareAtPrice, setCompareAtPrice] = useState(
    variant.compareAtPrice === null ? '' : variant.compareAtPrice.toFixed(2),
  );

  useEffect(() => {
    setSku(variant.sku);
    setLabel(variant.label);
    setNetWeightG(String(variant.netWeightG));
    setPrice(variant.price.toFixed(2));
    setCompareAtPrice(variant.compareAtPrice === null ? '' : variant.compareAtPrice.toFixed(2));
  }, [variant]);

  const weight = Number(netWeightG);
  const dirty =
    sku !== variant.sku ||
    label !== variant.label ||
    netWeightG !== String(variant.netWeightG) ||
    price !== variant.price.toFixed(2) ||
    compareAtPrice !== (variant.compareAtPrice === null ? '' : variant.compareAtPrice.toFixed(2));

  const onHand = variant.stock?.onHandQty ?? 0;

  return (
    <li className={'admin-variant' + (variant.isArchived ? ' is-archived' : '')}>
      <div className="admin-variant-main">
        <div className="admin-field">
          <label htmlFor={`admin-var-sku-${variant.id}`}>SKU</label>
          <input
            id={`admin-var-sku-${variant.id}`}
            type="text"
            maxLength={255}
            value={sku}
            disabled={archived || variant.isArchived || !canUpdate}
            onChange={(event) => setSku(event.target.value)}
          />
        </div>

        <div className="admin-field">
          <label htmlFor={`admin-var-label-${variant.id}`}>লেবেল</label>
          <input
            id={`admin-var-label-${variant.id}`}
            type="text"
            maxLength={255}
            value={label}
            disabled={archived || variant.isArchived || !canUpdate}
            onChange={(event) => setLabel(event.target.value)}
          />
        </div>

        <div className="admin-field">
          <label htmlFor={`admin-var-weight-${variant.id}`}>নেট ওজন (গ্রাম)</label>
          <input
            id={`admin-var-weight-${variant.id}`}
            type="number"
            min={1}
            step={1}
            value={netWeightG}
            disabled={archived || variant.isArchived || !canUpdate}
            onChange={(event) => setNetWeightG(event.target.value)}
          />
        </div>

        <div className="admin-field">
          <label htmlFor={`admin-var-price-${variant.id}`}>দাম</label>
          <input
            id={`admin-var-price-${variant.id}`}
            type="text"
            inputMode="decimal"
            value={price}
            disabled={archived || variant.isArchived || !canUpdate}
            onChange={(event) => setPrice(event.target.value)}
          />
        </div>

        <div className="admin-field">
          <label htmlFor={`admin-var-compare-${variant.id}`}>তুলনামূলক দাম</label>
          <input
            id={`admin-var-compare-${variant.id}`}
            type="text"
            inputMode="decimal"
            value={compareAtPrice}
            disabled={archived || variant.isArchived || !canUpdate}
            onChange={(event) => setCompareAtPrice(event.target.value)}
          />
        </div>

        {canUpdate && !archived && !variant.isArchived ? (
          <div className="admin-inline-actions">
            <button
              type="button"
              className="btn admin-small"
              disabled={busy || !dirty || !Number.isFinite(weight) || weight <= 0 || price.trim() === ''}
              onClick={() =>
                void onUpdate({
                  sku: sku.trim(),
                  label: label.trim(),
                  netWeightG: weight,
                  price: price.trim(),
                  compareAtPrice: compareAtPrice.trim() === '' ? null : compareAtPrice.trim(),
                })
              }
            >
              সংরক্ষণ
            </button>
          </div>
        ) : null}

        {!archived && canArchive && !variant.isArchived ? (
          <div className="admin-inline-actions">
            <button
              type="button"
              className="btn admin-small admin-danger"
              disabled={busy}
              onClick={() => {
                if (!window.confirm('এই ভ্যারিয়েন্টটি আর্কাইভ করবেন?')) return;
                void onArchive();
              }}
            >
              আর্কাইভ
            </button>
          </div>
        ) : null}
      </div>

      {canAdjustStock && !archived && !variant.isArchived ? (
        <StockForm
          variantId={variant.id}
          onHand={onHand}
          busy={busy}
          onSubmit={(input) => onAdjustStock(input)}
        />
      ) : (
        <p className="admin-variant-stock">মজুদ: {onHand}</p>
      )}
    </li>
  );
}

function StockForm({
  variantId,
  onHand,
  busy,
  onSubmit,
}: {
  variantId: string;
  onHand: number;
  busy: boolean;
  onSubmit: (input: { quantityDelta: number; direction: 'in' | 'out'; reason: string }) => Promise<void>;
}) {
  const [quantity, setQuantity] = useState('');
  const [direction, setDirection] = useState<'in' | 'out'>('in');
  const [reason, setReason] = useState('');

  const amount = Number(quantity);

  return (
    <form
      className="admin-stock-form"
      onSubmit={(event) => {
        event.preventDefault();
        if (!Number.isFinite(amount) || amount <= 0 || reason.trim() === '') return;
        void onSubmit({ quantityDelta: Math.floor(amount), direction, reason: reason.trim() });
        setQuantity('');
        setReason('');
      }}
    >
      <p className="admin-variant-stock">বর্তমান মজুদ: {onHand}</p>

      <div className="admin-field">
        <label htmlFor={`admin-stock-qty-${variantId}`}>পরিমাণ</label>
        <input
          id={`admin-stock-qty-${variantId}`}
          type="number"
          min={1}
          step={1}
          value={quantity}
          onChange={(event) => setQuantity(event.target.value)}
        />
      </div>

      <div className="admin-field">
        <label htmlFor={`admin-stock-dir-${variantId}`}>ধরন</label>
        <select
          id={`admin-stock-dir-${variantId}`}
          value={direction}
          onChange={(event) => setDirection(event.target.value === 'out' ? 'out' : 'in')}
        >
          <option value="in">স্টক ইন</option>
          <option value="out">স্টক আউট</option>
        </select>
      </div>

      <div className="admin-field">
        <label htmlFor={`admin-stock-reason-${variantId}`}>কারণ</label>
        <input
          id={`admin-stock-reason-${variantId}`}
          type="text"
          maxLength={500}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          placeholder="যেমন: সরবরাহকারীর কাছ থেকে নতুন মাল"
        />
      </div>

      <button
        type="submit"
        className="btn admin-small"
        disabled={busy || !Number.isFinite(amount) || amount <= 0 || reason.trim() === ''}
      >
        মজুত পরিবর্তন
      </button>
    </form>
  );
}

function NewVariantForm({
  busy,
  onSubmit,
}: {
  busy: boolean;
  onSubmit: (input: {
    sku: string;
    label: string;
    netWeightG: number;
    price: string;
    compareAtPrice: string | null;
  }) => Promise<void>;
}) {
  const [sku, setSku] = useState('');
  const [label, setLabel] = useState('');
  const [netWeightG, setNetWeightG] = useState('');
  const [price, setPrice] = useState('');
  const [compareAtPrice, setCompareAtPrice] = useState('');

  const weight = Number(netWeightG);

  return (
    <form
      className="admin-new-variant"
      onSubmit={(event) => {
        event.preventDefault();
        if (sku.trim() === '' || label.trim() === '' || price.trim() === '') return;
        void onSubmit({
          sku: sku.trim(),
          label: label.trim(),
          netWeightG: Number.isFinite(weight) && weight > 0 ? Math.floor(weight) : 0,
          price: price.trim(),
          compareAtPrice: compareAtPrice.trim() === '' ? null : compareAtPrice.trim(),
        });
        setSku('');
        setLabel('');
        setNetWeightG('');
        setPrice('');
        setCompareAtPrice('');
      }}
    >
      <h4>নতুন ভ্যারিয়েন্ট</h4>

      <div className="admin-field">
        <label htmlFor="admin-nv-sku">SKU</label>
        <input
          id="admin-nv-sku"
          type="text"
          required
          maxLength={255}
          value={sku}
          onChange={(event) => setSku(event.target.value)}
        />
      </div>

      <div className="admin-field">
        <label htmlFor="admin-nv-label">লেবেল</label>
        <input
          id="admin-nv-label"
          type="text"
          required
          maxLength={255}
          value={label}
          onChange={(event) => setLabel(event.target.value)}
        />
      </div>

      <div className="admin-field">
        <label htmlFor="admin-nv-weight">নেট ওজন (গ্রাম)</label>
        <input
          id="admin-nv-weight"
          type="number"
          min={1}
          step={1}
          required
          value={netWeightG}
          onChange={(event) => setNetWeightG(event.target.value)}
        />
      </div>

      <div className="admin-field">
        <label htmlFor="admin-nv-price">দাম</label>
        <input
          id="admin-nv-price"
          type="text"
          required
          inputMode="decimal"
          value={price}
          onChange={(event) => setPrice(event.target.value)}
        />
      </div>

      <div className="admin-field">
        <label htmlFor="admin-nv-compare">তুলনামূলক দাম</label>
        <input
          id="admin-nv-compare"
          type="text"
          inputMode="decimal"
          value={compareAtPrice}
          onChange={(event) => setCompareAtPrice(event.target.value)}
        />
      </div>

      <button type="submit" className="btn admin-small" disabled={busy}>
        ভ্যারিয়েন্ট যোগ করুন
      </button>
    </form>
  );
}

/** The permissions the staff member has, read out of the session. */
export { productPermissions } from './productManagerRules.ts';
export { listItemLabel, stateLabel } from './productManagerRules.ts';
export const PRODUCT_STATES = PRODUCT_STATE_LABELS;
