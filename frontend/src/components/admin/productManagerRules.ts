// The plain rules of the product manager.
//
// These live apart from the React screen so they can be checked without a
// browser: who may do what in the product area, and how a product is named
// and labelled on the screen.

import type { AdminProductListItem } from '../../lib/adminProductTypes.ts';

/** The five permissions the product area uses. The server asks for the same ones. */
export type ProductPermissions = {
  canView: boolean;
  canCreate: boolean;
  canUpdate: boolean;
  canArchive: boolean;
  canAdjustStock: boolean;
};

/**
 * The permissions the staff member has in the product area.
 *
 * The Owner holds everything. Everybody else holds exactly what the server
 * said they hold.
 */
export function productPermissions(staff: { permissions?: string[]; isOwner?: boolean } | null): ProductPermissions {
  const holds = (code: string): boolean => {
    if (!staff) return false;
    if (staff.isOwner) return true;
    return Array.isArray(staff.permissions) && staff.permissions.includes(code);
  };
  return {
    canView: holds('products.view'),
    canCreate: holds('products.create'),
    canUpdate: holds('products.update'),
    canArchive: holds('products.archive'),
    canAdjustStock: holds('inventory.adjust'),
  };
}

/** The name to show on a row of the list. */
export function listItemLabel(item: Pick<AdminProductListItem, 'nameBn' | 'nameEn' | 'slug'>): string {
  return item.nameBn.trim() || item.nameEn?.trim() || item.slug;
}

/** The state of a product, in one word. */
export type ProductState = 'archived' | 'public' | 'draft';

export const PRODUCT_STATE_LABELS: Record<ProductState, string> = {
  archived: 'আর্কাইভ',
  public: 'পাবলিক',
  draft: 'খসড়া',
};

/** The label of a state. */
export function stateLabel(state: ProductState): string {
  return PRODUCT_STATE_LABELS[state];
}

/** The media permissions, which are separate from the product ones. */
export type MediaPermissions = {
  canViewImages: boolean;
  canUploadImages: boolean;
  canUpdateImages: boolean;
  canDeleteImages: boolean;
};

/**
 * The media permissions the staff member has.
 *
 * The pictures have their own codes, exactly as the server has them:
 * `media.view`, `media.upload`, `media.update` and `media.delete`.
 */
export function mediaPermissions(staff: { permissions?: string[]; isOwner?: boolean } | null): MediaPermissions {
  const holds = (code: string): boolean => {
    if (!staff) return false;
    if (staff.isOwner) return true;
    return Array.isArray(staff.permissions) && staff.permissions.includes(code);
  };
  return {
    canViewImages: holds('media.view'),
    canUploadImages: holds('media.upload'),
    canUpdateImages: holds('media.update'),
    canDeleteImages: holds('media.delete'),
  };
}

/**
 * The order the pictures are shown in.
 *
 * The primary picture comes first, then the rest by their order. The order is
 * a number on each picture, so it is written on the picture that moves.
 */
export function orderImages<T extends { isPrimary: boolean; sortOrder: number }>(images: T[]): T[] {
  return [...images].sort(
    (a, b) => Number(b.isPrimary) - Number(a.isPrimary) || a.sortOrder - b.sortOrder,
  );
}

/**
 * The order numbers the pictures carry after one of them moved.
 *
 * The pictures are shown with the primary one first and the rest by their
 * order number. So the order number of a picture is not its place in the
 * list: the primary picture is shown first whatever its number is, and two
 * pictures may carry the same number.
 *
 * Swapping two numbers therefore does not always swap two pictures. The
 * whole list is renumbered in the order it is shown instead: the picture
 * that moved takes the number of the place it moved to, and the pictures
 * that did not move keep their place. The primary picture is shown first
 * whatever its number is, so it keeps the number it has and the rest are
 * numbered from one.
 *
 * The result holds the number of every picture. The caller writes the
 * numbers that really changed.
 */
export function reorderedSortOrders<T extends { id: string; isPrimary: boolean; sortOrder: number }>(
  images: T[],
  index: number,
  direction: -1 | 1,
): Map<string, number> {
  const ordered = orderImages(images);
  const result = new Map<string, number>();
  if (index < 0 || index >= ordered.length) return result;
  const target = index + direction;
  if (target < 0 || target >= ordered.length) return result;

  // The pictures in the order they are shown after the move.
  const moved = [...ordered];
  const [movedPicture] = moved.splice(index, 1);
  moved.splice(target, 0, movedPicture);

  // The numbers follow the shown order. The primary picture is shown first
  // whatever its number is, so it keeps the number it has and the rest are
  // numbered from one, in the order they are shown.
  const primary = moved.find((image) => image.isPrimary);
  let next = 1;
  for (const image of moved) {
    if (image === primary) {
      result.set(image.id, image.sortOrder);
      continue;
    }
    result.set(image.id, next);
    next += 1;
  }
  return result;
}

/**
 * The new order of a picture that is moved one place up or down.
 *
 * This is the number of the picture that moves, when it is the only picture
 * that has to be written. It is the number of the place the picture moves
 * to, so the picture really passes the one it moves past.
 */
export function swappedSortOrder(
  images: { isPrimary: boolean; sortOrder: number }[],
  index: number,
  direction: -1 | 1,
): number {
  const ordered = orderImages(images);
  if (index < 0 || index >= ordered.length) return 0;
  const target = index + direction;
  if (target < 0 || target >= ordered.length) return ordered[index].sortOrder;

  // The numbers of the pictures in the order they are shown, made unique.
  const used = new Set<number>();
  const numbers: number[] = [];
  for (const image of ordered) {
    let number = image.sortOrder;
    while (used.has(number)) number += 1;
    used.add(number);
    numbers.push(number);
  }

  // The moving picture takes the number of the place it moves to. When the
  // two pictures already carry the same number, the moving picture is given
  // a number below it, so it really passes the other one.
  const free = numbers[index];
  const taken = numbers[target];
  if (taken === free) {
    let number = taken - 1;
    while (used.has(number)) number -= 1;
    return number;
  }
  return taken;
}
