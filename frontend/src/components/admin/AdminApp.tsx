// The admin area.
//
// It shows the sign-in page until there is a session. The session is kept in
// `sessionStorage`, so it ends when the tab is closed. The token is never put
// into the URL and never shown on the page.

import { useCallback, useEffect, useState } from 'react';
import { adminApi } from '../../lib/adminApi.ts';
import { clearSession, loadSession, saveSession } from '../../lib/adminSession.ts';
import { hasAdminRole, type AdminImage, type AdminStaffMember } from '../../lib/adminTypes.ts';
import { canManageStaff, type PermissionCatalogue } from '../../lib/adminPermissions.ts';
import { AdminLogin } from './AdminLogin.tsx';
import { AdminProducts } from './AdminProducts.tsx';
import { AdminStaffManager } from './AdminStaffManager.tsx';

type Session = {
  token: string;
  staff: {
    id: string;
    email: string;
    fullName: string;
    roleCodes: string[];
    permissions: string[];
    isOwner: boolean;
  };
};

export function AdminApp() {
  const [session, setSession] = useState<Session | null>(() => loadSession());
  const [busy, setBusy] = useState(false);
  const [loginError, setLoginError] = useState<string | null>(null);

  const [products, setProducts] = useState<{ id: string; slug: string; name: string }[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [images, setImages] = useState<AdminImage[]>([]);
  const [imagesLoading, setImagesLoading] = useState(false);

  // The staff area. Only the Owner may open it, so the tab is hidden from
  // everybody else and the server refuses it in any case.
  const [tab, setTab] = useState<'products' | 'staff'>('products');
  const [staffMembers, setStaffMembers] = useState<AdminStaffMember[]>([]);
  const [catalogue, setCatalogue] = useState<PermissionCatalogue | null>(null);

  const token = session?.token ?? null;

  // A token that the server no longer accepts ends the session here too.
  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    const client = adminApi;
    client
      .me()
      .then((staff) => {
        if (cancelled) return;
        setSession((prev) => (prev ? { ...prev, staff } : prev));
      })
      .catch(() => {
        if (cancelled) return;
        clearSession();
        setSession(null);
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  const loadProducts = useCallback(async () => {
    const client = adminApi;
    const list = await client.products();
    setProducts(list);
    setSelectedId((current) => current ?? list[0]?.id ?? null);
  }, []);

  useEffect(() => {
    if (!token) return;
    void loadProducts().catch(() => setProducts([]));
  }, [token, loadProducts]);

  const loadImages = useCallback(async (productId: string) => {
    setImagesLoading(true);
    try {
      const client = adminApi;
      const list = await client.images(productId);
      setImages(list.items);
    } finally {
      setImagesLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!token || !selectedId) return;
    void loadImages(selectedId).catch(() => setImages([]));
  }, [token, selectedId, loadImages]);

  const handleLogin = async (values: { email: string; password: string; totpCode: string }) => {
    setBusy(true);
    setLoginError(null);
    try {
      const result = await adminApi.login(values.email, values.password, values.totpCode);
      if (!hasAdminRole(result.staff)) {
        clearSession();
        setLoginError('এই অ্যাকাউন্টের অনুমতি নেই।');
        return;
      }
      saveSession({ token: result.token, staff: result.staff });
      setSession({ token: result.token, staff: result.staff });
    } finally {
      setBusy(false);
    }
  };

  const loadStaff = useCallback(async () => {
    const client = adminApi;
    const [list, permissions] = await Promise.all([client.staff(), client.permissions()]);
    setStaffMembers(list.items);
    setCatalogue(permissions);
  }, []);

  const owner = session?.staff ? canManageStaff(session.staff) : false;

  useEffect(() => {
    if (!token || !owner) return;
    void loadStaff().catch(() => setStaffMembers([]));
  }, [token, owner, loadStaff]);

  const handleLogout = async () => {
    await adminApi.logout();
    clearSession();
    setSession(null);
    setProducts([]);
    setImages([]);
    setSelectedId(null);
  };

  if (!session) {
    return <AdminLogin onSubmit={handleLogin} busy={busy} error={loginError} />;
  }

  return (
    <div className="admin-app">
      <header className="admin-header">
        <div>
          <h1 className="admin-title">অ্যাডমিন</h1>
          <p className="admin-subtitle">
            {session.staff.fullName || session.staff.email} · {session.staff.roleCodes.join(', ')}
          </p>
        </div>
        <button type="button" className="btn admin-small" onClick={() => void handleLogout()}>
          সাইন আউট
        </button>
      </header>

      <nav className="admin-tabs">
        <button
          type="button"
          className={'admin-tab' + (tab === 'products' ? ' is-active' : '')}
          onClick={() => setTab('products')}
        >
          পণ্য
        </button>
        {owner ? (
          <button
            type="button"
            className={'admin-tab' + (tab === 'staff' ? ' is-active' : '')}
            onClick={() => setTab('staff')}
          >
            স্টাফ
          </button>
        ) : null}
      </nav>

      {tab === 'staff' && owner ? (
        <AdminStaffManager
          staff={staffMembers}
          catalogue={catalogue}
          busy={busy}
          onCreate={async (input) => {
            await adminApi.createStaff(input);
            await loadStaff();
          }}
          onSetPermissions={async (staffId, permissions) => {
            await adminApi.setStaffPermissions(staffId, permissions);
            await loadStaff();
          }}
          onSuspend={async (staffId, reason) => {
            await adminApi.suspendStaff(staffId, reason);
            await loadStaff();
          }}
          onReactivate={async (staffId, reason) => {
            await adminApi.reactivateStaff(staffId, reason);
            await loadStaff();
          }}
        />
      ) : (
        <AdminProducts
          products={products}
          selectedId={selectedId}
          images={images}
          imagesLoading={imagesLoading}
          onSelect={setSelectedId}
          onUpload={async (productId, file, altText) => {
            await adminApi.uploadImage(productId, file, altText);
            await loadImages(productId);
          }}
          onUpdate={async (productId, imageId, change) => {
            await adminApi.updateImage(productId, imageId, change);
            await loadImages(productId);
          }}
          onDelete={async (productId, imageId) => {
            await adminApi.deleteImage(productId, imageId);
            await loadImages(productId);
          }}
        />
      )}
    </div>
  );
}
