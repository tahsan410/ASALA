// Which picture to show. Priority: the picture from the API (Cloudinary) > a local sample picture for the
// sample products > a neutral placeholder. The sample pictures can be removed once real photos are uploaded.

export const PLACEHOLDER_IMAGE = '/brand/asala-logo.webp';
export const CATEGORY_FALLBACK_IMAGE = '/images/collection.webp';

const SAMPLE_PRODUCT_IMAGES = new Map<string, string>([
  ['sylheti-premium-tea', '/images/tea-tin.webp'],
  ['signature-collection', '/images/collection.webp'],
  ['premium-spice-blend', '/images/spice-blend.webp'],
  ['premium-cow-ghee', '/images/ghee.webp'],
  ['honey-glazed-nuts-mix', '/images/honey-nuts.webp'],
  ['tea-gift-collection', '/images/tea-set.webp'],
]);

const SAMPLE_CATEGORY_IMAGES = new Map<string, string>([
  ['tea', '/images/tea-tin.webp'],
  ['honey', '/images/collection.webp'],
  ['spices', '/images/spice-blend.webp'],
  ['ghee', '/images/ghee.webp'],
  ['honey-nuts', '/images/honey-nuts.webp'],
  ['tea-gift', '/images/tea-set.webp'],
]);

export function productImageSrc(slug: string, apiUrl: string | null): string {
  return apiUrl || SAMPLE_PRODUCT_IMAGES.get(slug) || PLACEHOLDER_IMAGE;
}

export function categoryImageSrc(slug: string, apiUrl: string | null): string {
  return apiUrl || SAMPLE_CATEGORY_IMAGES.get(slug) || CATEGORY_FALLBACK_IMAGE;
}
