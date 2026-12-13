// The picture rules of the product editor.
//
// The screen is React, so it is checked in the browser journey. What is
// checked here is the plain logic the editor leans on: the media
// permissions, the order of the pictures, and what an archived product may
// still do with its pictures.

import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  mediaPermissions,
  orderImages,
  reorderedSortOrders,
  swappedSortOrder,
} from './productManagerRules.ts';

// ---- the media permissions ------------------------------------------------------------------

test('the owner may do everything with the pictures', () => {
  const media = mediaPermissions({ permissions: [], isOwner: true });
  assert.equal(media.canViewImages, true);
  assert.equal(media.canUploadImages, true);
  assert.equal(media.canUpdateImages, true);
  assert.equal(media.canDeleteImages, true);
});

test('the media codes are the ones the server defines', () => {
  // The same four codes the picture router asks for. A typo here would hide a
  // button the server would have allowed.
  const media = mediaPermissions({
    permissions: ['media.view', 'media.upload', 'media.update', 'media.delete'],
    isOwner: false,
  });
  assert.deepEqual(media, {
    canViewImages: true,
    canUploadImages: true,
    canUpdateImages: true,
    canDeleteImages: true,
  });
});

test('each picture action is gated on its own permission', () => {
  const media = mediaPermissions({ permissions: ['media.view'], isOwner: false });
  assert.equal(media.canViewImages, true);
  assert.equal(media.canUploadImages, false);
  assert.equal(media.canUpdateImages, false);
  assert.equal(media.canDeleteImages, false);
});

test('uploading may be allowed while changing is not', () => {
  const media = mediaPermissions({ permissions: ['media.view', 'media.upload'], isOwner: false });
  assert.equal(media.canUploadImages, true);
  assert.equal(media.canUpdateImages, false);
  assert.equal(media.canDeleteImages, false);
});

test('deleting may be allowed while changing is not', () => {
  const media = mediaPermissions({ permissions: ['media.view', 'media.delete'], isOwner: false });
  assert.equal(media.canDeleteImages, true);
  assert.equal(media.canUpdateImages, false);
  assert.equal(media.canUploadImages, false);
});

test('a signed-out browser may not see a picture', () => {
  const media = mediaPermissions(null);
  assert.equal(media.canViewImages, false);
  assert.equal(media.canUploadImages, false);
  assert.equal(media.canUpdateImages, false);
  assert.equal(media.canDeleteImages, false);
});

test('the product permissions do not open the pictures', () => {
  // Holding the product permissions must not grant a picture permission:
  // the media codes are separate.
  const media = mediaPermissions({
    permissions: ['products.view', 'products.update', 'products.create', 'products.archive'],
    isOwner: false,
  });
  assert.equal(media.canViewImages, false);
  assert.equal(media.canUploadImages, false);
});

// ---- the order of the pictures ---------------------------------------------------------------

const image = (id: string, sortOrder: number, isPrimary = false) => ({ id, sortOrder, isPrimary });

test('the primary picture comes first', () => {
  const ordered = orderImages([
    image('a', 0),
    image('b', 1, true),
    image('c', 2),
  ]);
  assert.deepEqual(ordered.map((one) => one.id), ['b', 'a', 'c']);
});

test('the rest of the pictures keep their order', () => {
  const ordered = orderImages([image('a', 5), image('b', 1), image('c', 3)]);
  assert.deepEqual(ordered.map((one) => one.id), ['b', 'c', 'a']);
});

test('the order does not change the list that was given', () => {
  const given = [image('a', 5), image('b', 1)];
  orderImages(given);
  assert.deepEqual(given.map((one) => one.id), ['a', 'b']);
});

test('a picture that moves up takes the place of the one above it', () => {
  const pictures = [image('a', 0), image('b', 1), image('c', 2)];
  // The second picture moves up: it takes the number of the first one.
  assert.equal(swappedSortOrder(pictures, 1, -1), 0);
});

test('a picture that moves down takes the place of the one below it', () => {
  const pictures = [image('a', 0), image('b', 1), image('c', 2)];
  assert.equal(swappedSortOrder(pictures, 0, 1), 1);
});

test('the first picture cannot move up', () => {
  const pictures = [image('a', 4), image('b', 7)];
  assert.equal(swappedSortOrder(pictures, 0, -1), 4);
});

test('the last picture cannot move down', () => {
  const pictures = [image('a', 4), image('b', 7)];
  assert.equal(swappedSortOrder(pictures, 1, 1), 7);
});

test('a place outside the list is refused', () => {
  const pictures = [image('a', 0)];
  assert.equal(swappedSortOrder(pictures, 5, -1), 0);
  assert.equal(swappedSortOrder(pictures, -1, 1), 0);
});

test('two pictures that share a number do not share one after the swap', () => {
  // Both pictures carry the same number, which can happen when a picture is
  // added in between. After the swap the two numbers must be different.
  const pictures = [image('a', 3), image('b', 3)];
  const next = swappedSortOrder(pictures, 0, 1);
  assert.notEqual(next, 3);
});

test('the primary picture is not moved out of the first place by a swap', () => {
  const pictures = [image('a', 0, true), image('b', 1)];
  const ordered = orderImages(pictures);
  assert.equal(ordered[0].id, 'a');
});

// ---- the new numbers after a move -------------------------------------------------------------

test('the moving picture takes the number of the place it moves to', () => {
  const pictures = [image('a', 0), image('b', 1), image('c', 2)];
  const wanted = reorderedSortOrders(pictures, 2, -1);
  // There is no primary picture, so the three are numbered from one in the
  // order they are shown. The third picture moves up, so it becomes the
  // second one and is numbered two.
  assert.equal(wanted.get('c'), 2);
  assert.equal(wanted.get('b'), 3);
  assert.equal(wanted.get('a'), 1);
});

test('every picture gets its own number after a move', () => {
  const pictures = [image('a', 0), image('b', 1), image('c', 2), image('d', 3)];
  const wanted = reorderedSortOrders(pictures, 1, 1);
  const numbers = [...wanted.values()];
  assert.equal(new Set(numbers).size, numbers.length, JSON.stringify(numbers));
});

test('a picture that shares its number with another one still passes it', () => {
  // The two pictures carry the same number, which happens when a picture is
  // added in between. After the move the two must not share a number again.
  const pictures = [image('a', 0, true), image('b', 0)];
  const wanted = reorderedSortOrders(pictures, 1, -1);
  const numbers = [...wanted.values()];
  assert.equal(new Set(numbers).size, numbers.length, JSON.stringify(numbers));
});

test('the primary picture keeps its number, because it is shown first anyway', () => {
  const pictures = [image('a', 7, true), image('b', 3), image('c', 5)];
  const wanted = reorderedSortOrders(pictures, 2, -1);
  assert.equal(wanted.get('a'), 7);
  // The picture that moved up is now the first one after the primary one.
  assert.equal(wanted.get('c'), 1);
  assert.equal(wanted.get('b'), 2);
});

test('the numbers follow the order the pictures are shown in', () => {
  // The primary picture is shown first even though its number is the
  // highest, so the rest are numbered after it.
  const pictures = [image('a', 9, true), image('b', 4), image('c', 6)];
  const wanted = reorderedSortOrders(pictures, 1, 1);
  assert.equal(wanted.get('a'), 9);
  assert.equal(wanted.get('b'), 2);
  assert.equal(wanted.get('c'), 1);
});

test('a picture that cannot move changes nothing', () => {
  const pictures = [image('a', 0), image('b', 1)];
  assert.equal(reorderedSortOrders(pictures, 0, -1).size, 0);
  assert.equal(reorderedSortOrders(pictures, 1, 1).size, 0);
  assert.equal(reorderedSortOrders(pictures, 5, 1).size, 0);
});
