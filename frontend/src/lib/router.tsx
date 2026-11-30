// A very small router (no extra library): the address bar is the single source of truth for the page
// ("/", "/products/<slug>") and for the filters ("?category=&q=&sort=").
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type AnchorHTMLAttributes,
  type MouseEvent,
  type ReactNode,
} from 'react';
import { scrollToId } from './scroll';
import { buildSearch, matchRoute, parseFilters, type Filters, type Route } from './urlState.ts';

type Loc = { pathname: string; search: string };
type NavigateOptions = { replace?: boolean };
type RouterApi = { loc: Loc; navigate: (to: string, options?: NavigateOptions) => void };

const RouterContext = createContext<RouterApi | null>(null);

const readLocation = (): Loc => ({ pathname: window.location.pathname, search: window.location.search });
const sameLocation = (a: Loc, b: Loc) => a.pathname === b.pathname && a.search === b.search;

export function RouterProvider({ children }: { children: ReactNode }) {
  const [loc, setLoc] = useState<Loc>(readLocation);

  useEffect(() => {
    const onPop = () => setLoc((prev) => (sameLocation(prev, readLocation()) ? prev : readLocation()));
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  const navigate = useCallback((to: string, options: NavigateOptions = {}) => {
    const url = new URL(to, window.location.href);
    if (url.origin !== window.location.origin) {
      window.location.assign(url.href);
      return;
    }
    const target = url.pathname + url.search + url.hash;
    if (target !== window.location.pathname + window.location.search + window.location.hash) {
      if (options.replace) window.history.replaceState(null, '', target);
      else window.history.pushState(null, '', target);
    }
    setLoc((prev) => (sameLocation(prev, readLocation()) ? prev : readLocation()));
    if (options.replace) return; // typing in the search box must not move the page
    window.setTimeout(() => {
      if (url.hash.length > 1) scrollToId(decodeURIComponent(url.hash.slice(1)));
      else window.scrollTo({ top: 0, behavior: 'instant' });
    }, 0);
  }, []);

  const api = useMemo<RouterApi>(() => ({ loc, navigate }), [loc, navigate]);
  return <RouterContext.Provider value={api}>{children}</RouterContext.Provider>;
}

export function useRouter(): RouterApi {
  const ctx = useContext(RouterContext);
  if (!ctx) throw new Error('useRouter must be used inside RouterProvider');
  return ctx;
}

type LinkProps = Omit<AnchorHTMLAttributes<HTMLAnchorElement>, 'href'> & { to: string };

/**
 * A normal link that changes the page without reloading it. "#section" links scroll to the section when
 * it is on the current page, otherwise they open the home page at that section.
 */
export function Link({ to, onClick, children, ...rest }: LinkProps) {
  const { loc, navigate } = useRouter();
  const hashOnly = to.startsWith('#');
  const href = hashOnly ? (loc.pathname === '/' ? `${loc.pathname}${loc.search}${to}` : `/${to}`) : to;

  const handleClick = (event: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(event);
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || rest.target === '_blank') {
      return;
    }
    event.preventDefault();
    if (hashOnly) {
      const id = to.slice(1);
      if (document.getElementById(id)) scrollToId(id);
      else navigate(`/${to}`);
      return;
    }
    navigate(to);
  };

  return (
    <a {...rest} href={href} onClick={handleClick}>
      {children}
    </a>
  );
}

/** The current page and filters, plus a function to change the filters. */
export function useFilters(): { route: Route; filters: Filters; setFilters: (patch: Partial<Filters>) => void } {
  const { loc, navigate } = useRouter();
  const route = useMemo(() => matchRoute(loc.pathname), [loc.pathname]);
  const filters = useMemo(() => parseFilters(loc.search), [loc.search]);
  const onHome = route.name === 'home';

  const setFilters = useCallback(
    (patch: Partial<Filters>) => {
      const search = buildSearch({ ...filters, ...patch });
      if (onHome) navigate(`/${search}`, { replace: true });
      else navigate(`/${search}#products`);
    },
    [filters, onHome, navigate],
  );

  return { route, filters, setFilters };
}
