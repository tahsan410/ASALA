// The admin area.
//
// It shows the sign-in page until there is a session. The session is kept in
// `sessionStorage`, so it ends when the tab is closed. The token is never put
// into the URL and never shown on the page.

import { useCallback, useEffect, useState } from 'react';
import { adminApi } from '../../lib/adminApi.ts';
import { clearSession, loadSession, saveSession } from '../../lib/adminSession.ts';
import { hasAdminRole, type AdminImage, type AdminStaffMember } from '../../lib/adminTypes.ts';
import { canManageStaff, hasPermission, type PermissionCatalogue } from '../../lib/adminPermissions.ts';
import type {
  AdminCategoryOption,
  AdminProduct,
  AdminProductListItem,
} from '../../lib/adminProductTypes.ts';
import type {
  AdminOrder,
  AdminOrderListItem,
  AdminOrderStatus,
} from '../../lib/adminOrderTypes.ts';
import type { AdminCancelReason } from '../../lib/adminOrderActionTypes.ts';
import { AdminLogin } from './AdminLogin.tsx';
import { AdminOrders } from './AdminOrders.tsx';
import { AdminProducts } from './AdminProducts.tsx';
import { AdminStaffManager } from './AdminStaffManager.tsx';
import { ProductManager, productPermissions } from './ProductManager.tsx';
import { CategoryManager } from './CategoryManager.tsx';
import type { AdminCategory } from '../../lib/adminCategoryTypes.ts';
import { mediaPermissions } from './productManagerRules.ts';
import { orderWriteErrorMessage, type OrderWritePermissions } from './orderWriteRules.ts';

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
  const [tab, setTab] = useState<'products' | 'manage' | 'categories' | 'staff' | 'orders'>('products');
  const [staffMembers, setStaffMembers] = useState<AdminStaffMember[]>([]);
  const [catalogue, setCatalogue] = useState<PermissionCatalogue | null>(null);

  // The product manager. It is a list of every product in every state, so a
  // draft and an archived product can always be found again.
  const [managedProducts, setManagedProducts] = useState<AdminProductListItem[]>([]);
  const [managedTotal, setManagedTotal] = useState(0);
  const [managedCategories, setManagedCategories] = useState<AdminCategoryOption[]>([]);
  const [managedSelected, setManagedSelected] = useState<AdminProduct | null>(null);
  const [managedSearch, setManagedSearch] = useState('');
  const [managedLoading, setManagedLoading] = useState(false);
  const [managedError, setManagedError] = useState<string | null>(null);

  // The category manager. It keeps the archived categories too, so an admin
  // can always find a category again.
  const [managedCategoriesAll, setManagedCategoriesAll] = useState<AdminCategory[]>([]);
  const [managedCategoriesAllLoading, setManagedCategoriesAllLoading] = useState(false);
  const [managedCategoriesAllError, setManagedCategoriesAllError] = useState<string | null>(null);

  // The pictures of the open product. They have their own API and their own
  // permissions, so they are kept apart from the product itself.
  const [managedImages, setManagedImages] = useState<AdminImage[]>([]);
  const [managedImagesLoading, setManagedImagesLoading] = useState(false);

  // The order manager. The list is every order in every state, with the search
  // and the filters. The open order is kept apart, because the detail is a
  // bigger answer than the list.
  const [orders, setOrders] = useState<AdminOrderListItem[]>([]);
  const [ordersTotal, setOrdersTotal] = useState(0);
  const [ordersLimit] = useState(50);
  const [ordersOffset, setOrdersOffset] = useState(0);
  const [orderSearch, setOrderSearch] = useState('');
  const [orderStatus, setOrderStatus] = useState<AdminOrderStatus | ''>('');
  const [ordersLoading, setOrdersLoading] = useState(false);
  const [ordersError, setOrdersError] = useState<string | null>(null);
  const [selectedOrder, setSelectedOrder] = useState<AdminOrder | null>(null);
  const [selectedOrderLoading, setSelectedOrderLoading] = useState(false);
  // The write actions. The error is shown next to the buttons, and the busy
  // flag stops a second press while a write is running.
  const [orderActionBusy, setOrderActionBusy] = useState(false);
  const [orderActionError, setOrderActionError] = useState<string | null>(null);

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

  const permissions = productPermissions(session?.staff ?? null);
  const media = mediaPermissions(session?.staff ?? null);

  /**
   * The category manager list.
   *
   * This is the MANAGER list: it shows the archived categories too. It is
   * never the dropdown list, which only holds the active, unarchived ones.
   */
  const loadManagedCategoryList = useCallback(async () => {
    setManagedCategoriesAllLoading(true);
    setManagedCategoriesAllError(null);
    try {
      const client = adminApi;
      const list = await client.categoryManagerList();
      setManagedCategoriesAll(list.items);
    } catch (cause) {
      setManagedCategoriesAll([]);
      setManagedCategoriesAllError(
        cause instanceof Error ? cause.message : 'ক্যাটাগরি লোড করা যায়নি।',
      );
    } finally {
      setManagedCategoriesAllLoading(false);
    }
  }, []);


  const categoryPermissions = {
    canView: hasPermission(session?.staff ?? null, 'categories.view'),
    canManage: hasPermission(session?.staff ?? null, 'categories.manage'),
  };

  useEffect(() => {
    if (!token || !categoryPermissions.canView) return;
    void loadManagedCategoryList();
  }, [token, categoryPermissions.canView, loadManagedCategoryList]);


  const loadManagedList = useCallback(
    async (search: string) => {
      setManagedLoading(true);
      try {
        const client = adminApi;
        const list = await client.adminProducts({ search: search === '' ? undefined : search, limit: 100 });
        setManagedProducts(list.items);
        setManagedTotal(list.total);
      } finally {
        setManagedLoading(false);
      }
    },
    [],
  );

  const loadManagedCategories = useCallback(async () => {
    const client = adminApi;
    const list = await client.categories();
    setManagedCategories(list.items);
  }, []);

  /**
   * The pictures of one product.
   *
   * The pictures have their own API, so they are fetched on their own and
   * shown as soon as they arrive. The product itself is never held back by
   * them.
   */
  const loadManagedImages = useCallback(async (productId: string) => {
    setManagedImagesLoading(true);
    try {
      const client = adminApi;
      const list = await client.images(productId);
      setManagedImages(list.items);
    } catch {
      setManagedImages([]);
    } finally {
      setManagedImagesLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!token || !permissions.canView) return;
    void loadManagedList(managedSearch).catch(() => {
      setManagedProducts([]);
      setManagedTotal(0);
    });
    void loadManagedCategories().catch(() => setManagedCategories([]));
  }, [token, permissions.canView, managedSearch, loadManagedList, loadManagedCategories]);

  const openProduct = useCallback(async (productId: string) => {
    const client = adminApi;
    const product = await client.product(productId);
    setManagedSelected(product);
    // The pictures are fetched on their own, so the editor opens right away.
    void loadManagedImages(productId);
  }, [loadManagedImages]);

  /** A picture is changed or removed: the list is read again. */
  const refreshManagedImages = useCallback(async () => {
    if (!managedSelected) return;
    await loadManagedImages(managedSelected.id);
  }, [loadManagedImages, managedSelected]);

  /** Replaces the open product after a write, so the editor never drifts. */
  const refreshSelected = useCallback(async (product: AdminProduct) => {
    setManagedSelected(product);
  }, []);

  const refreshManaged = useCallback(async () => {
    await loadManagedList(managedSearch);
  }, [loadManagedList, managedSearch]);

  /**
   * The order list.
   *
   * A failure empties the list and shows the message. It never leaves a stale
   * order on screen, because an old order next to a new answer is worse than
   * no order at all.
   */
  const loadOrders = useCallback(
    async (search: string, status: AdminOrderStatus | '', offset: number) => {
      setOrdersLoading(true);
      setOrdersError(null);
      try {
        const client = adminApi;
        const list = await client.adminOrders({
          search: search === '' ? undefined : search,
          status: status === '' ? undefined : status,
          limit: ordersLimit,
          offset,
        });
        setOrders(list.items);
        setOrdersTotal(list.total);
        setOrdersOffset(offset);
      } catch (cause) {
        setOrders([]);
        setOrdersTotal(0);
        setOrdersError(cause instanceof Error ? cause.message : 'অর্ডার আনা যায়নি।');
      } finally {
        setOrdersLoading(false);
      }
    },
    [ordersLimit],
  );

  /** One order in full. */
  const openOrder = useCallback(async (orderId: string) => {
    setSelectedOrderLoading(true);
    try {
      const client = adminApi;
      setSelectedOrder(await client.adminOrder(orderId));
    } catch {
      setSelectedOrder(null);
    } finally {
      setSelectedOrderLoading(false);
    }
  }, []);

  /**
   * One order write.
   *
   * The order is read again after every write, so the screen never drifts from
   * the server: the answer of a write is thin, and the detail is the truth.
   * A refusal shows the server's own code, so the person sees why it failed.
   */
  const runOrderAction = useCallback(
    async (action: () => Promise<unknown>, orderId?: string) => {
      setOrderActionBusy(true);
      setOrderActionError(null);
      try {
        await action();
        if (orderId) {
          const client = adminApi;
          setSelectedOrder(await client.adminOrder(orderId));
        }
        await loadOrders(orderSearch, orderStatus, ordersOffset);
      } catch (cause) {
        const code =
          cause && typeof cause === 'object' && 'code' in cause
            ? String((cause as { code?: unknown }).code ?? '')
            : null;
        setOrderActionError(
          orderWriteErrorMessage(code, 'কাজটি করা যায়নি। আবার চেষ্টা করুন।'),
        );
      } finally {
        setOrderActionBusy(false);
      }
    },
    [loadOrders, orderSearch, orderStatus, ordersOffset],
  );

  const orderPermissions: OrderWritePermissions = {
    canView: hasPermission(session?.staff ?? null, 'orders.view'),
    canUpdate: hasPermission(session?.staff ?? null, 'orders.update'),
    canCancel: hasPermission(session?.staff ?? null, 'orders.cancel'),
    canVerifyPayments: hasPermission(session?.staff ?? null, 'payments.verify'),
  };

  const owner = session?.staff ? canManageStaff(session.staff) : false;
  const canViewOrders = hasPermission(session?.staff ?? null, 'orders.view');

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
        {permissions.canView ? (
          <button
            type="button"
            className={'admin-tab' + (tab === 'manage' ? ' is-active' : '')}
            onClick={() => setTab('manage')}
          >
            পণ্য ব্যবস্থাপনা
          </button>
        ) : null}
        {categoryPermissions.canView ? (
          <button
            type="button"
            className={'admin-tab' + (tab === 'categories' ? ' is-active' : '')}
            onClick={() => setTab('categories')}
          >
            ক্যাটাগরি
          </button>
        ) : null}
        {canViewOrders ? (
          <button
            type="button"
            className={'admin-tab' + (tab === 'orders' ? ' is-active' : '')}
            onClick={() => {
              setTab('orders');
              void loadOrders(orderSearch, orderStatus, ordersOffset);
            }}
          >
            অর্ডার
          </button>
        ) : null}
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

      {tab === 'orders' && canViewOrders ? (
        <AdminOrders
          orders={orders}
          total={ordersTotal}
          limit={ordersLimit}
          offset={ordersOffset}
          loading={ordersLoading}
          error={ordersError}
          selected={selectedOrder}
          selectedLoading={selectedOrderLoading}
          filters={{ search: orderSearch, status: orderStatus }}
          onFiltersChange={(next) => {
            setOrderSearch(next.search);
            setOrderStatus(next.status);
            void loadOrders(next.search, next.status, 0);
          }}
          onSelect={(orderId) => void openOrder(orderId)}
          onPage={(offset) => void loadOrders(orderSearch, orderStatus, offset)}
          permissions={orderPermissions}
          actionBusy={orderActionBusy}
          actionError={orderActionError}
          actions={{
            onConfirm: async (orderId) =>
              runOrderAction(() => adminApi.confirmOrder(orderId), orderId),
            onChangeStatus: async (orderId, status) =>
              runOrderAction(() => adminApi.changeOrderStatus(orderId, status), orderId),
            onCancel: async (orderId, reasonCode: AdminCancelReason, note) =>
              runOrderAction(() => adminApi.cancelOrder(orderId, reasonCode, note || undefined), orderId),
            onDeliver: async (orderId) =>
              runOrderAction(() => adminApi.deliverOrder(orderId), orderId),
            onAddNote: async (orderId, note) =>
              runOrderAction(() => adminApi.addOrderNote(orderId, note), orderId),
            onVerifyPayment: async (paymentId) =>
              runOrderAction(() => adminApi.verifyPayment(paymentId)),
            onRejectPayment: async (paymentId, reason) =>
              runOrderAction(() => adminApi.rejectPayment(paymentId, reason)),
          }}
        />
      ) : tab === 'staff' && owner ? (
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
      ) : tab === 'categories' ? (
        <CategoryManager
          categories={managedCategoriesAll}
          loading={managedCategoriesAllLoading}
          error={managedCategoriesAllError}
          canView={categoryPermissions.canView}
          canManage={categoryPermissions.canManage}
          onRefresh={() => void loadManagedCategoryList()}
          onCreate={async (input) => {
            await adminApi.createCategory(input);
            await loadManagedCategoryList();
          }}
          onUpdate={async (categoryId, input) => {
            await adminApi.updateCategory(categoryId, input);
            await loadManagedCategoryList();
          }}
          onActivate={async (categoryId) => {
            await adminApi.activateCategory(categoryId);
            await loadManagedCategoryList();
          }}
          onDeactivate={async (categoryId) => {
            await adminApi.deactivateCategory(categoryId);
            await loadManagedCategoryList();
          }}
          onArchive={async (categoryId) => {
            await adminApi.archiveCategory(categoryId);
            await loadManagedCategoryList();
          }}
        />
      ) : tab === 'manage' ? (
        <ProductManager
          products={managedProducts}
          total={managedTotal}
          categories={managedCategories}
          selected={managedSelected}
          loading={managedLoading}
          canView={permissions.canView}
          canCreate={permissions.canCreate}
          canUpdate={permissions.canUpdate}
          canArchive={permissions.canArchive}
          canAdjustStock={permissions.canAdjustStock}
          canViewImages={media.canViewImages}
          canUploadImages={media.canUploadImages}
          canUpdateImages={media.canUpdateImages}
          canDeleteImages={media.canDeleteImages}
          images={managedImages}
          imagesLoading={managedImagesLoading}
          onSearch={setManagedSearch}
          onRefresh={() => void refreshManaged()}
          onSelect={(productId) => {
            void openProduct(productId).catch((cause) => setManagedError(String(cause)));
          }}
          onCreate={async (input) => {
            const product = await adminApi.createProduct(input);
            await refreshManaged();
            await refreshSelected(product);
          }}
          onUpdate={async (productId, input) => {
            const product = await adminApi.updateProduct(productId, input);
            await refreshManaged();
            await refreshSelected(product);
          }}
          onActivate={async (productId) => {
            const product = await adminApi.activateProduct(productId);
            await refreshManaged();
            await refreshSelected(product);
          }}
          onDeactivate={async (productId) => {
            const product = await adminApi.deactivateProduct(productId);
            await refreshManaged();
            await refreshSelected(product);
          }}
          onArchive={async (productId) => {
            const product = await adminApi.archiveProduct(productId);
            await refreshManaged();
            await refreshSelected(product);
          }}
          onCreateVariant={async (productId, input) => {
            const product = await adminApi.createVariant(productId, input);
            await refreshSelected(product);
          }}
          onUpdateVariant={async (productId, variantId, input) => {
            const product = await adminApi.updateVariant(productId, variantId, input);
            await refreshSelected(product);
          }}
          onArchiveVariant={async (productId, variantId) => {
            const product = await adminApi.archiveVariant(productId, variantId);
            await refreshSelected(product);
          }}
          onAdjustStock={async (productId, variantId, input) => {
            await adminApi.adjustStock(productId, variantId, input);
            const product = await adminApi.product(productId);
            await refreshManaged();
            await refreshSelected(product);
          }}
          onUploadImage={async (productId, file, altText) => {
            await adminApi.uploadImage(productId, file, altText);
            await refreshManagedImages();
          }}
          onUpdateImage={async (productId, imageId, change) => {
            await adminApi.updateImage(productId, imageId, change);
            await refreshManagedImages();
          }}
          onDeleteImage={async (productId, imageId) => {
            await adminApi.deleteImage(productId, imageId);
            await refreshManagedImages();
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


