// SAMPLE catalogue for the storefront shell (M1). Names, prices and photos are temporary samples.
// In M2 this file is replaced by data from the API; the shape below is what the pages rely on.

export type Category = {
  id: string;
  label: string; // tile title
  shortLabel: string; // text put in the search box when the tile is clicked
  image: string;
  alt: string;
};

export type Product = {
  id: string;
  name: string;
  categoryId: string;
  keywords: string[]; // extra words the search box matches
  price: number; // BDT
  compareAtPrice: number | null; // previous price, BDT
  image: string;
  alt: string;
};

export const categories: Category[] = [
  { id: 'tea', label: 'সিলেটি চা', shortLabel: 'চা', image: '/images/tea-tin.webp', alt: 'ASALA সিলেটি চায়ের টিন' },
  { id: 'honey', label: 'খাঁটি মধু', shortLabel: 'মধু', image: '/images/collection.webp', alt: 'ASALA পণ্যের সংগ্রহ' },
  { id: 'spices', label: 'প্রাকৃতিক মসলা', shortLabel: 'মসলা', image: '/images/spice-blend.webp', alt: 'ASALA স্পাইস ব্লেন্ড' },
  { id: 'ghee', label: 'ঘি', shortLabel: 'ঘি', image: '/images/ghee.webp', alt: 'ASALA কাউ ঘি' },
  { id: 'honey-nuts', label: 'মধু ও বাদামের মিশ্রণ', shortLabel: 'হানি নাটস', image: '/images/honey-nuts.webp', alt: 'ASALA হানি-গ্লেজড নাটস মিক্স' },
  { id: 'tea-gift', label: 'চা গিফট সেট', shortLabel: 'গিফট', image: '/images/tea-set.webp', alt: 'ASALA চা গিফট সেট' },
];

export const products: Product[] = [
  { id: 'sylheti-premium-tea', name: 'ASALA সিলেটি প্রিমিয়াম চা', categoryId: 'tea', keywords: ['চা', 'tea', 'sylhet'], price: 350, compareAtPrice: 420, image: '/images/tea-tin.webp', alt: 'ASALA সিলেটি প্রিমিয়াম চা' },
  { id: 'signature-collection', name: 'ASALA সিগনেচার কালেকশন', categoryId: 'honey', keywords: ['মধু', 'honey', 'collection'], price: 550, compareAtPrice: 650, image: '/images/collection.webp', alt: 'ASALA সিগনেচার কালেকশন' },
  { id: 'premium-spice-blend', name: 'ASALA প্রিমিয়াম স্পাইস ব্লেন্ড', categoryId: 'spices', keywords: ['মসলা', 'spice'], price: 280, compareAtPrice: 330, image: '/images/spice-blend.webp', alt: 'ASALA প্রিমিয়াম স্পাইস ব্লেন্ড' },
  { id: 'premium-cow-ghee', name: 'ASALA প্রিমিয়াম কাউ ঘি', categoryId: 'ghee', keywords: ['ঘি', 'ghee'], price: 650, compareAtPrice: 750, image: '/images/ghee.webp', alt: 'ASALA প্রিমিয়াম কাউ ঘি' },
  { id: 'honey-glazed-nuts-mix', name: 'ASALA হানি-গ্লেজড নাটস মিক্স', categoryId: 'honey-nuts', keywords: ['হানি নাটস', 'বাদাম', 'nuts', 'honey'], price: 450, compareAtPrice: 520, image: '/images/honey-nuts.webp', alt: 'ASALA হানি-গ্লেজড নাটস মিক্স' },
  { id: 'tea-gift-collection', name: 'ASALA টি গিফট কালেকশন', categoryId: 'tea-gift', keywords: ['চা', 'গিফট', 'tea', 'gift'], price: 500, compareAtPrice: 590, image: '/images/tea-set.webp', alt: 'ASALA টি গিফট কালেকশন' },
];

export function productById(id: string): Product | undefined {
  return products.find((p) => p.id === id);
}
