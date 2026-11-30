import { useState } from 'react';
import { Announcement } from './components/Announcement';
import { CartDrawer, FloatingCart } from './components/CartUi';
import { Categories, ProductGrid } from './components/Catalog';
import { Features, Newsletter, Story, Testimonials } from './components/Content';
import { Footer } from './components/Footer';
import { Header } from './components/Header';
import { Hero, Intro } from './components/Hero';
import { NotFound } from './components/NotFound';
import { ProductPage } from './components/ProductPage';
import { RouterProvider, useFilters } from './lib/router';
import { scrollToId } from './lib/scroll';
import { CartProvider } from './state/cart';
import { ToastProvider } from './state/toast';

function Storefront() {
  const { route, filters, setFilters } = useFilters();
  const [searchOpen, setSearchOpen] = useState(false);

  const changeQuery = (value: string) => {
    // the first letter typed on the home page jumps to the product list
    if (route.name === 'home' && filters.q.trim() === '' && value.trim() !== '') scrollToId('products');
    setFilters({ q: value });
  };

  return (
    <>
      <a className="skip-link" href={route.name === 'home' ? '#products' : '#product-detail'}>
        পণ্যে যান
      </a>
      <Announcement />
      <Header searchOpen={searchOpen} onToggleSearch={() => setSearchOpen((v) => !v)} query={filters.q} onQueryChange={changeQuery} />
      {route.name === 'home' && (
        <main id="home">
          <Hero />
          <Intro />
          <Categories />
          <ProductGrid filters={filters} setFilters={setFilters} />
          <Features />
          <Story />
          <Testimonials />
          <Newsletter />
        </main>
      )}
      {route.name === 'product' && (
        <main id="product-page">
          <ProductPage key={route.slug} slug={route.slug} />
        </main>
      )}
      {route.name === 'notFound' && (
        <main id="not-found">
          <NotFound />
        </main>
      )}
      <Footer />
      <FloatingCart />
      <CartDrawer />
    </>
  );
}

export default function App() {
  return (
    <RouterProvider>
      <ToastProvider>
        <CartProvider>
          <Storefront />
        </CartProvider>
      </ToastProvider>
    </RouterProvider>
  );
}
