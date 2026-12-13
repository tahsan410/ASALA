// The rules of the admin product API, as the browser sees them.
//
// The browser checks the shape of every answer before it puts anything on the
// screen, so a broken answer must give an empty list rather than a crash.

import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  parseAdminCategoryList,
  parseAdminProduct,
  parseAdminProductImage,
  parseAdminProductList,
  parseAdminProductListItem,
  parseAdminProductState,
  parseAdminStockAdjustment,
  parseAdminVariant,
  productLabel,
  productStateLabel,
} from './adminProductTypes.ts';

// ---- reading one product ------------------------------------------------------------------

test('parseAdminProduct reads the whole product', () => {
  const product = parseAdminProduct({
    id: 'p1',
    slug: 'sylheti-tea',
    nameBn: 'সিলেটি চা',
    nameEn: 'Sylheti Tea',
    categoryId: 'c1',
    categoryName: 'চা',
    shortDescription: 'ঝাল মিষ্টি',
    description: 'বিস্তারিত',
    ingredients: 'চা পাতা',
    usageInstructions: 'গরম পানিতে',
    specifications: { ওজন: '250g' },
    isActive: true,
    isArchived: false,
    isFeatured: false,
    isPublic: true,
    seoTitle: null,
    seoDescription: null,
    variants: [],
    images: [],
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-02T00:00:00Z',
  });

  assert.ok(product);
  assert.equal(product.id, 'p1');
  assert.equal(product.slug, 'sylheti-tea');
  assert.equal(product.nameBn, 'সিলেটি চা');
  assert.equal(product.categoryName, 'চা');
  assert.equal(product.isPublic, true);
  assert.equal(product.isArchived, false);
  assert.deepEqual(product.specifications, { ওজন: '250g' });
});

test('the product has no attributes field', () => {
  // There is no `attributes` column, so the API does not offer one. The
  // browser must not show a field that nothing would ever save.
  const product = parseAdminProduct({ id: 'p1', attributes: { প্রথম: true } });
  assert.ok(product);
  assert.equal('attributes' in product, false);
});

test('parseAdminProduct of an odd answer gives nothing', () => {
  assert.equal(parseAdminProduct(null), null);
  assert.equal(parseAdminProduct('nope'), null);
  assert.equal(parseAdminProduct({}), null);
  assert.equal(parseAdminProduct({ id: '' }), null);
});

test('parseAdminProduct fills the missing pieces with safe values', () => {
  const product = parseAdminProduct({ id: 'p1' });
  assert.ok(product);
  assert.equal(product.nameBn, '');
  assert.equal(product.variants.length, 0);
  assert.equal(product.images.length, 0);
  assert.equal(product.isActive, false);
  assert.equal(product.isPublic, false);
  assert.deepEqual(product.specifications, {});
});

test('a product keeps only the variants and the pictures it can use', () => {
  const product = parseAdminProduct({
    id: 'p1',
    variants: [{ id: 'v1' }, { noId: true }, 'nope'],
    images: [{ id: 'i1' }, { noId: true }],
  });
  assert.ok(product);
  assert.equal(product.variants.length, 1);
  assert.equal(product.variants[0].id, 'v1');
  assert.equal(product.images.length, 1);
  assert.equal(product.images[0].id, 'i1');
});

// ---- one variant --------------------------------------------------------------------------

test('parseAdminVariant reads the price and the stock', () => {
  const variant = parseAdminVariant({
    id: 'v1',
    productId: 'p1',
    sku: 'TEA-250',
    label: '২৫০ গ্রাম',
    netWeightG: 250,
    price: 350.5,
    compareAtPrice: 420,
    isActive: true,
    sortOrder: 0,
    isArchived: false,
    stock: { onHandQty: 12, availableQty: 10, lowStockThreshold: 5 },
  });

  assert.ok(variant);
  assert.equal(variant.sku, 'TEA-250');
  assert.equal(variant.price, 350.5);
  assert.equal(variant.compareAtPrice, 420);
  assert.equal(variant.stock?.onHandQty, 12);
  assert.equal(variant.stock?.availableQty, 10);
  assert.equal(variant.stock?.lowStockThreshold, 5);
});

test('a variant without a stock has none', () => {
  const variant = parseAdminVariant({ id: 'v1' });
  assert.ok(variant);
  assert.equal(variant.stock, null);
  assert.equal(variant.compareAtPrice, null);
});

test('parseAdminVariant of an odd answer gives nothing', () => {
  assert.equal(parseAdminVariant(null), null);
  assert.equal(parseAdminVariant({}), null);
});

// ---- one picture --------------------------------------------------------------------------

test('parseAdminProductImage reads the picture', () => {
  const image = parseAdminProductImage({
    id: 'i1',
    url: 'https://example.com/a.png',
    altText: 'চা পাতা',
    sortOrder: 2,
    isPrimary: true,
  });
  assert.ok(image);
  assert.equal(image.url, 'https://example.com/a.png');
  assert.equal(image.altText, 'চা পাতা');
  assert.equal(image.sortOrder, 2);
  assert.equal(image.isPrimary, true);
});

test('parseAdminProductImage of an odd answer gives nothing', () => {
  assert.equal(parseAdminProductImage(null), null);
  assert.equal(parseAdminProductImage({}), null);
});

// ---- the list -----------------------------------------------------------------------------

test('parseAdminProductList reads the rows and the total', () => {
  const list = parseAdminProductList({
    items: [
      {
        id: 'p1',
        slug: 'tea',
        nameBn: 'চা',
        nameEn: 'Tea',
        categoryName: 'চা',
        isActive: true,
        isArchived: false,
        isFeatured: false,
        isPublic: true,
        variantCount: 2,
        activeVariantCount: 1,
        totalStock: 30,
        minPrice: 350,
        primaryImageUrl: 'https://example.com/a.png',
        updatedAt: '2026-01-01T00:00:00Z',
      },
    ],
    total: 1,
  });

  assert.equal(list.items.length, 1);
  assert.equal(list.total, 1);
  assert.equal(list.items[0].totalStock, 30);
  assert.equal(list.items[0].minPrice, 350);
  assert.equal(list.items[0].activeVariantCount, 1);
  assert.equal(list.items[0].variantCount, 2);
});

test('parseAdminProductList of an odd answer gives an empty list', () => {
  assert.deepEqual(parseAdminProductList(null), { items: [], total: 0 });
  assert.deepEqual(parseAdminProductList('nope'), { items: [], total: 0 });
  assert.deepEqual(parseAdminProductList({ items: 'nope' }), { items: [], total: 0 });
});

test('parseAdminProductList drops the rows without an id', () => {
  const list = parseAdminProductList({ items: [{ id: 'p1' }, { nameBn: 'no id' }, 'nope'], total: 3 });
  assert.equal(list.items.length, 1);
});

test('parseAdminProductListItem of an odd answer gives nothing', () => {
  assert.equal(parseAdminProductListItem(null), null);
  assert.equal(parseAdminProductListItem({}), null);
});

// ---- the categories ------------------------------------------------------------------------

test('parseAdminCategoryList reads the categories', () => {
  const list = parseAdminCategoryList({
    items: [{ id: 'c1', slug: 'cha', nameBn: 'চা', nameEn: 'Tea' }],
  });
  assert.equal(list.items.length, 1);
  assert.equal(list.items[0].id, 'c1');
  assert.equal(list.items[0].nameBn, 'চা');
});

test('parseAdminCategoryList of an odd answer gives an empty list', () => {
  assert.deepEqual(parseAdminCategoryList(null), { items: [] });
  assert.deepEqual(parseAdminCategoryList({ items: 'nope' }), { items: [] });
});

// ---- the answers to a write -----------------------------------------------------------------

test('parseAdminStockAdjustment reads the result of an adjustment', () => {
  const adjustment = parseAdminStockAdjustment({
    adjustmentId: 'a1',
    variantId: 'v1',
    quantityDelta: 50,
    onHandQty: 120,
    reason: 'নতুন মাল',
  });
  assert.ok(adjustment);
  assert.equal(adjustment.quantityDelta, 50);
  assert.equal(adjustment.onHandQty, 120);
  assert.equal(adjustment.reason, 'নতুন মাল');
});

test('parseAdminStockAdjustment without a variant gives nothing', () => {
  assert.equal(parseAdminStockAdjustment({ adjustmentId: 'a1' }), null);
  assert.equal(parseAdminStockAdjustment(null), null);
});

test('parseAdminProductState reads the product of a lifecycle change', () => {
  const state = parseAdminProductState({ product: { id: 'p1', isArchived: true } });
  assert.ok(state);
  assert.equal(state.product.id, 'p1');
  assert.equal(state.product.isArchived, true);
});

test('parseAdminProductState of an odd answer gives nothing', () => {
  assert.equal(parseAdminProductState(null), null);
  assert.equal(parseAdminProductState({ product: {} }), null);
  assert.equal(parseAdminProductState({}), null);
});

// ---- the names and the states ------------------------------------------------------------------

test('the label of a product is the Bangla name', () => {
  assert.equal(productLabel({ nameBn: 'সিলেটি চা', nameEn: 'Sylheti Tea' }), 'সিলেটি চা');
});

test('a product without a Bangla name falls back to the English one', () => {
  assert.equal(productLabel({ nameBn: '', nameEn: 'Sylheti Tea' }), 'Sylheti Tea');
  assert.equal(productLabel({ nameBn: '   ', nameEn: 'Sylheti Tea' }), 'Sylheti Tea');
});

test('a product without any name has no label', () => {
  assert.equal(productLabel({ nameBn: '', nameEn: null }), '');
});

test('an archived product is archived, whatever else it is', () => {
  assert.equal(productStateLabel({ isArchived: true, isActive: true, isPublic: true }), 'archived');
  assert.equal(productStateLabel({ isArchived: true, isActive: false, isPublic: false }), 'archived');
});

test('a product that is active and public is public', () => {
  assert.equal(productStateLabel({ isArchived: false, isActive: true, isPublic: true }), 'public');
});

test('anything else is a draft', () => {
  assert.equal(productStateLabel({ isArchived: false, isActive: true, isPublic: false }), 'draft');
  assert.equal(productStateLabel({ isArchived: false, isActive: false, isPublic: false }), 'draft');
});
