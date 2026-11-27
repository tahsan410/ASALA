import { useMemo, useState } from 'react';
import { Announcement } from './components/Announcement';
import { CartDrawer, FloatingCart } from './components/CartUi';
import { Categories, ProductGrid } from './components/Catalog';
import { Features, Newsletter, Story, Testimonials } from './components/Content';
import { Footer } from './components/Footer';
import { Header } from './components/Header';
import { Hero, Intro } from './components/Hero';
import { products, type Category } from './data/products';
import { filterProducts } from './lib/filter';
import { scrollToId } from './lib/scroll';
import { CartProvider } from './state/cart';
import { ToastProvider } from './state/toast';

function Storefront() {
  const [searchOpen, setSearchOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [categoryId, setCategoryId] = useState<string | null>(null);

  const visible = useMemo(() => filterProducts(products, query, categoryId), [query, categoryId]);
  const filtered = categoryId !== null || query.trim() !== '';

  const changeQuery = (value: string) => {
    if (query.trim() === '' && value.trim() !== '') scrollToId('products');
    setQuery(value);
    setCategoryId(null);
  };

  const pickCategory = (category: Category) => {
    setCategoryId(category.id);
    setQuery(category.shortLabel);
    setSearchOpen(true);
  };

  const clearFilter = () => {
    setQuery('');
    setCategoryId(null);
  };

  return (
    <>
      <a className="skip-link" href="#products">
        পণ্যে যান
      </a>
      <Announcement />
      <Header searchOpen={searchOpen} onToggleSearch={() => setSearchOpen((v) => !v)} query={query} onQueryChange={changeQuery} />
      <main id="home">
        <Hero />
        <Intro />
        <Categories onPick={pickCategory} />
        <ProductGrid items={visible} filtered={filtered} onClear={clearFilter} />
        <Features />
        <Story />
        <Testimonials />
        <Newsletter />
      </main>
      <Footer />
      <FloatingCart />
      <CartDrawer />
    </>
  );
}

export default function App() {
  return (
    <ToastProvider>
      <CartProvider>
        <Storefront />
      </CartProvider>
    </ToastProvider>
  );
}
