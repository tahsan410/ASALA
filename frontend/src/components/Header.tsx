import { useEffect, useRef, useState } from 'react';
import { navLinks, site } from '../data/site';
import { Link } from '../lib/router';
import { useCart } from '../state/cart';
import { useToast } from '../state/toast';
import { CartIcon, HeartIcon, MenuIcon, SearchIcon } from './Icons';

export function Brand() {
  return (
    <Link className="brand" to="#home" aria-label="ASALA Home">
      <span className="brand-symbol">
        <img
          className="brand-mark"
          src="/brand/emblem.png"
          alt=""
        />
        <img
          className="brand-arabic"
          src="/brand/asala-arabic.png"
          alt="أصالة"
        />
      </span>

      <span className="brand-copy">
        <span className="brand-name">{site.name}</span>
        <span className="brand-sub">{site.tagline}</span>
      </span>
    </Link>
  );
}
type Props = {
  searchOpen: boolean;
  onToggleSearch: () => void;
  query: string;
  onQueryChange: (value: string) => void;
};

export function Header({ searchOpen, onToggleSearch, query, onQueryChange }: Props) {
  const { count, open } = useCart();
  const { show } = useToast();
  const [menuOpen, setMenuOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (searchOpen) inputRef.current?.focus();
  }, [searchOpen]);

  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setMenuOpen(false);
    const onResize = () => window.innerWidth > 760 && setMenuOpen(false);
    document.addEventListener('keydown', onKey);
    window.addEventListener('resize', onResize);
    return () => {
      document.removeEventListener('keydown', onKey);
      window.removeEventListener('resize', onResize);
    };
  }, [menuOpen]);

  return (
    <header className="header">
      <nav className="nav" aria-label="প্রধান মেনু">
        <button
          className="icon-btn menu-toggle"
          aria-label="মেনু"
          aria-expanded={menuOpen}
          aria-controls="mobileLinks"
          onClick={() => setMenuOpen((v) => !v)}
        >
          <MenuIcon />
        </button>
        <Brand />
        <div className="links">
          {navLinks.map((l) => (
            <Link key={l.href} to={l.href}>
              {l.label}
            </Link>
          ))}
        </div>
        <div className="actions">
          <button className="icon-btn" aria-label="খুঁজুন" aria-expanded={searchOpen} onClick={onToggleSearch}>
            <SearchIcon />
          </button>
          <button className="icon-btn" aria-label="উইশলিস্ট" onClick={() => show('আপনার পছন্দের তালিকা তৈরি হচ্ছে')}>
            <HeartIcon />
          </button>
          <button className="icon-btn" aria-label={`কার্ট, ${count} টি পণ্য`} onClick={open}>
            <CartIcon />
            <span className="cart-count" aria-hidden="true">
              {count}
            </span>
          </button>
        </div>
        <div className={'mobile-links' + (menuOpen ? ' show' : '')} id="mobileLinks">
          {navLinks.map((l) => (
            <Link key={l.href} to={l.href} onClick={() => setMenuOpen(false)}>
              {l.label}
            </Link>
          ))}
        </div>
      </nav>
      <div className={'search-panel' + (searchOpen ? ' show' : '')}>
        <input
          ref={inputRef}
          type="search"
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          placeholder="আপনার পছন্দের পণ্য খুঁজুন..."
          aria-label="পণ্য খুঁজুন"
        />
      </div>
    </header>
  );
}
