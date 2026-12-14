// The permission catalogue in the browser.
//
// The catalogue is closed: the server defines it and the browser mirrors it.
// The list here is what the Owner sees in the staff manager, so it must match
// `backend/app/admin/permissions.py`. A code that is not in this list is never
// sent to the server.
//
// The `staff.*` codes are Owner-only. The Owner is the one account that holds
// them, so the staff manager never offers them to anybody else.

/** One permission the Owner may hand to a staff member. */
export type PermissionDefinition = {
  code: string;
  description: string;
  ownerOnly: boolean;
  /** True for the codes that are held for a later milestone: not grantable yet. */
  reserved: boolean;
};

/** A named group of permissions, offered as a shortcut in the staff manager. */
export type PermissionGroup = {
  code: string;
  name: string;
  permissions: string[];
};

/** Every permission, with the groups that collect them. */
export type PermissionCatalogue = {
  permissions: PermissionDefinition[];
  groups: PermissionGroup[];
};

/** The codes only the designated Owner may hold. */
export const OWNER_ONLY_PERMISSION_CODES: readonly string[] = [
  'staff.view',
  'staff.create',
  'staff.update',
  'staff.suspend',
  'settings.manage',
  'audit.view',
];

/**
 * The codes that may be offered to an ordinary staff member.
 *
 * The server is the authority (`backend/app/admin/permissions.py`); this list
 * mirrors it so the Owner never picks a code that the server then refuses.
 */
export const GRANTABLE_PERMISSION_CODES: readonly string[] = [
  'products.view',
  'products.create',
  'products.update',
  'products.archive',
  'categories.view',
  'categories.manage',
  'inventory.view',
  'inventory.adjust',
  'media.view',
  'media.upload',
  'media.update',
  'media.delete',
  'orders.view',
  'orders.update',
  'orders.cancel',
  'payments.view',
  'payments.verify',
];

/**
 * The codes that exist but may not be granted yet.
 *
 * `shipments.manage` is held back: the shipment work is not part of M8, so the
 * code is not offered. The server refuses it as well, so offering it would
 * only let the Owner pick something that then fails.
 */
export const RESERVED_PERMISSION_CODES: readonly string[] = ['shipments.manage'];

/** True when the code may only sit on the Owner's account. */
export function isOwnerOnlyPermission(code: string): boolean {
  return OWNER_ONLY_PERMISSION_CODES.includes(code);
}

/**
 * True when the staff member may use this permission.
 *
 * The Owner holds every permission. Everybody else holds exactly what the
 * server said they hold.
 */
export function hasPermission(staff: { permissions?: string[]; isOwner?: boolean } | null, code: string): boolean {
  if (!staff) return false;
  if (staff.isOwner) return true;
  return Array.isArray(staff.permissions) && staff.permissions.includes(code);
}

/** True when the staff member may manage the staff area. Only the Owner may. */
export function canManageStaff(staff: { permissions?: string[]; isOwner?: boolean } | null): boolean {
  if (!staff) return false;
  // The `staff.*` codes are Owner-only, so the Owner is the only account that
  // can ever hold one. The flag is the authority: a grant is never a way to
  // become the Owner, so a permission list alone never grants staff
  // management.
  return staff.isOwner === true;
}

/**
 * The codes that may be offered for one account.
 *
 * The Owner-only codes are never offered: the Owner already holds them, and
 * nobody else ever may. The reserved codes are never offered either: the
 * server refuses to grant them, so offering them would only let the Owner
 * pick something that then fails.
 */
export function grantablePermissions(catalogue: PermissionCatalogue | null): PermissionDefinition[] {
  if (!catalogue) return [];
  return catalogue.permissions.filter((permission) => !permission.ownerOnly && !permission.reserved);
}

/** Reads one unknown answer into a catalogue. Anything odd gives an empty one. */
export function parsePermissionCatalogue(data: unknown): PermissionCatalogue {
  if (typeof data !== 'object' || data === null) return { permissions: [], groups: [] };
  const raw = data as Record<string, unknown>;

  const permissions = Array.isArray(raw.permissions)
    ? raw.permissions
        .map((item) => {
          if (typeof item !== 'object' || item === null) return null;
          const row = item as Record<string, unknown>;
          const code = typeof row.code === 'string' ? row.code : '';
          if (!code) return null;
          return {
            code,
            description: typeof row.description === 'string' ? row.description : '',
            ownerOnly: row.ownerOnly === true,
            reserved: row.reserved === true,
          } satisfies PermissionDefinition;
        })
        .filter((item): item is PermissionDefinition => item !== null)
    : [];

  const groups = Array.isArray(raw.groups)
    ? raw.groups
        .map((item) => {
          if (typeof item !== 'object' || item === null) return null;
          const row = item as Record<string, unknown>;
          const code = typeof row.code === 'string' ? row.code : '';
          if (!code) return null;
          return {
            code,
            name: typeof row.name === 'string' ? row.name : '',
            permissions: Array.isArray(row.permissions)
              ? row.permissions.filter((permission): permission is string => typeof permission === 'string')
              : [],
          } satisfies PermissionGroup;
        })
        .filter((item): item is PermissionGroup => item !== null)
    : [];

  return { permissions, groups };
}
