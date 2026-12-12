// The list of products the admin can choose from, and the pictures of the one
// that is chosen.

import { useState } from 'react';
import { AdminImageManager } from './AdminImageManager.tsx';
import type { AdminImage } from '../../lib/adminTypes.ts';

export type AdminProductsProps = {
  products: { id: string; slug: string; name: string }[];
  selectedId: string | null;
  images: AdminImage[];
  imagesLoading?: boolean;
  onSelect: (productId: string) => void;
  onUpload: (productId: string, file: File, altText: string | null) => Promise<void>;
  onUpdate: (productId: string, imageId: string, change: { altText?: string | null; sortOrder?: number; isPrimary?: boolean }) => Promise<void>;
  onDelete: (productId: string, imageId: string) => Promise<void>;
};

export function AdminProducts({
  products,
  selectedId,
  images,
  imagesLoading = false,
  onSelect,
  onUpload,
  onUpdate,
  onDelete,
}: AdminProductsProps) {
  const [search, setSearch] = useState('');

  const shown = products.filter((product) => {
    const needle = search.trim().toLowerCase();
    if (needle === '') return true;
    return product.name.toLowerCase().includes(needle) || product.slug.toLowerCase().includes(needle);
  });

  return (
    <div className="admin-products">
      <aside className="admin-product-list">
        <div className="admin-field">
          <label htmlFor="admin-product-search">পণ্য খুঁজুন</label>
          <input
            id="admin-product-search"
            type="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="নাম বা স্লাগ"
          />
        </div>

        {shown.length === 0 ? (
          <p className="admin-empty">কোনো পণ্য পাওয়া যায়নি।</p>
        ) : (
          <ul>
            {shown.map((product) => (
              <li key={product.id}>
                <button
                  type="button"
                  className={'admin-product-button' + (product.id === selectedId ? ' is-selected' : '')}
                  aria-current={product.id === selectedId}
                  onClick={() => onSelect(product.id)}
                >
                  <span className="admin-product-name">{product.name}</span>
                  <span className="admin-product-slug">{product.slug}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </aside>

      <section className="admin-product-detail">
        {selectedId === null ? (
          <p className="admin-empty">ছবি দেখতে একটি পণ্য বেছে নিন।</p>
        ) : imagesLoading ? (
          <p className="admin-empty">ছবি আনা হচ্ছে...</p>
        ) : (
          <AdminImageManager
            productId={selectedId}
            images={images}
            onUpload={(file, altText) => onUpload(selectedId, file, altText)}
            onUpdate={(imageId, change) => onUpdate(selectedId, imageId, change)}
            onDelete={(imageId) => onDelete(selectedId, imageId)}
          />
        )}
      </section>
    </div>
  );
}
