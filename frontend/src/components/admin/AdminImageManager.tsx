// The picture manager of one product.
//
// What it does: shows the pictures, takes a new one, changes the text and the
// order, makes one the main picture and removes one.
//
// A picture the visitor picks is turned into a PNG or a WEBP by the browser
// first, so no format has to be converted by hand. The server checks the
// result again, so the checks here are a courtesy: the visitor does not wait
// for a round trip to learn that a file cannot be used.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toApiError } from '../../lib/apiError.ts';
import { browserImageTools, normalizeImage, type ImageTools } from '../../lib/imageNormalize.ts';
import type { AdminImage } from '../../lib/adminTypes.ts';
import { orderImages, reorderedSortOrders } from './productManagerRules.ts';

export type AdminImageManagerProps = {
  productId: string;
  images: AdminImage[];
  onUpload: (file: File, altText: string | null) => Promise<void>;
  onUpdate: (imageId: string, change: { altText?: string | null; sortOrder?: number; isPrimary?: boolean }) => Promise<void>;
  onDelete: (imageId: string) => Promise<void>;
  busy?: boolean;
  /**
   * The media permissions, which are separate from the product ones.
   *
   * Each action asks for its own permission, exactly as the server does:
   * `media.upload` to add a picture, `media.update` to change one and
   * `media.delete` to remove one. The browser hides what the server would
   * refuse anyway.
   */
  canUpload?: boolean;
  canUpdate?: boolean;
  canDelete?: boolean;
  /**
   * True when the pictures may not be changed at all.
   *
   * An archived product keeps its pictures, so the pictures are still shown,
   * but they cannot be changed any more: the product is gone from the shop
   * and must not be quietly rearranged.
   */
  readonly?: boolean;
};

export function AdminImageManager({
  productId,
  images,
  onUpload,
  onUpdate,
  onDelete,
  busy = false,
  canUpload = true,
  canUpdate = true,
  canDelete = true,
  readonly = false,
}: AdminImageManagerProps) {
  // An archived product is closed to every change, whatever the permissions say.
  const mayUpload = canUpload && !readonly;
  const mayUpdate = canUpdate && !readonly;
  const mayDelete = canDelete && !readonly;

  const fileInput = useRef<HTMLInputElement | null>(null);
  const [altText, setAltText] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const [working, setWorking] = useState<string | null>(null);

  // The browser parts are injected, so the rules can be tested without a browser.
  const imageTools = useMemo<ImageTools>(() => browserImageTools(), []);

  useEffect(() => {
    setAltText('');
    setProblem(null);
  }, [productId]);

  const ordered = useMemo(
    () => orderImages(images),
    [images],
  );

  /**
   * Moves a picture one place up or down.
   *
   * The whole list is renumbered in the order it is shown, because the order
   * number of a picture is not its place in the list: the primary picture is
   * shown first whatever its number is. The numbers that really changed are
   * written, one request per picture, so the server ends up with the order
   * that is on the screen.
   */
  const moveImage = useCallback(
    async (index: number, direction: -1 | 1) => {
      const wanted = reorderedSortOrders(images, index, direction);
      const changes = images
        .filter((image) => wanted.get(image.id) !== undefined && wanted.get(image.id) !== image.sortOrder)
        .map((image) => ({ image, sortOrder: wanted.get(image.id) as number }));
      for (const change of changes) {
        await onUpdate(change.image.id, { sortOrder: change.sortOrder });
      }
    },
    [images, onUpdate],
  );

  const run = useCallback(async (key: string, action: () => Promise<void>) => {
    setWorking(key);
    setProblem(null);
    try {
      await action();
    } catch (cause) {
      const apiError = toApiError(cause);
      setProblem(apiError.status === 403 ? 'এই অ্যাকাউন্টের অনুমতি নেই।' : apiError.message);
    } finally {
      setWorking(null);
    }
  }, []);

  /**
   * Uploads one picture.
   *
   * The browser decodes the picture and writes it out as a PNG or a WEBP. A
   * file name or a MIME type is never trusted: the picture is used only
   * because the browser really decoded it. An SVG is drawn as a picture and
   * is written out as a PNG, so no script inside it ever runs.
   *
   * The server checks the result again, so the checks here are a courtesy: the
   * visitor does not wait for a round trip to learn that a file cannot be
   * used.
   */
  const handleFile = async (file: File | null) => {
    if (!file) return;
    setProblem(null);
    await run('upload', async () => {
      const result = await normalizeImage(file, imageTools);
      if (!result.ok) {
        setProblem(result.problem.message);
        return;
      }
      await onUpload(result.image.file, altText.trim() === '' ? null : altText.trim());
      setAltText('');
      if (fileInput.current) fileInput.current.value = '';
    });
  };

  /**
   * Uploads several pictures, one after the other.
   *
   * The pictures go up one at a time on purpose: every upload is a request
   * with a file, and the server checks and commits each one by itself. If the
   * second picture is refused, the first one is already safely stored.
   */
  const handleFiles = async (files: File[]) => {
    if (files.length === 0) return;
    setProblem(null);
    for (const file of files) {
      await handleFile(file);
    }
    if (fileInput.current) fileInput.current.value = '';
  };

  return (
    <div className="admin-images">
      {!mayUpload ? (
        <p className="admin-notice">এই পণ্যের ছবি দেখা যাবে, কিন্তু আর বদলানো যাবে না।</p>
      ) : (
        <form
          className="admin-upload"
          onSubmit={(event) => {
            event.preventDefault();
            void handleFile(fileInput.current?.files?.[0] ?? null);
          }}
        >
          <div className="admin-field">
            <label htmlFor="admin-alt">বিকল্প লেখা (ঐচ্ছিক)</label>
            <input
              id="admin-alt"
              type="text"
              maxLength={500}
              value={altText}
              onChange={(event) => setAltText(event.target.value)}
              placeholder="যেমন: সিল্ভার টিনে চা পাতা"
            />
          </div>

          <div className="admin-field">
            <label htmlFor="admin-file">ছবি আপলোড করুন</label>
            <input
              id="admin-file"
              ref={fileInput}
              type="file"
              accept="image/*"
              multiple
              onChange={(event) => {
                const files = Array.from(event.target.files ?? []);
                void handleFiles(files);
              }}
            />
          </div>

          {problem && (
            <p className="admin-error" role="alert">
              {problem}
            </p>
          )}
        </form>
      )}

      {ordered.length === 0 ? (
        <p className="admin-empty">এই পণ্যের এখনো কোনো ছবি নেই।</p>
      ) : (
        <ul className="admin-image-list">
          {ordered.map((image, index) => (
            <li key={image.id} className={'admin-image' + (image.isPrimary ? ' is-primary' : '')}>
              <div className="admin-image-thumb">
                {image.url ? <img src={image.url} alt={image.altText ?? ''} loading="lazy" /> : <span className="admin-image-none">ছবি নেই</span>}
              </div>

              <div className="admin-image-body">
                <label className="admin-image-alt">
                  <span className="sr-only">বিকল্প লেখা</span>
                  <input
                    type="text"
                    maxLength={500}
                    defaultValue={image.altText ?? ''}
                    placeholder="বিকল্প লেখা"
                    disabled={!mayUpdate}
                    onBlur={(event) => {
                      const next = event.target.value.trim();
                      if (next === (image.altText ?? '')) return;
                      void run(`alt-${image.id}`, () => onUpdate(image.id, { altText: next === '' ? null : next }));
                    }}
                  />
                </label>

                <div className="admin-image-actions">
                  <button
                    type="button"
                    className="btn admin-small"
                    aria-label="ছবিটি উপরে সরান"
                    disabled={busy || !mayUpdate || working !== null || index === 0}
                    onClick={() => void run(`up-${image.id}`, () => moveImage(index, -1))}
                  >
                    উপরে
                  </button>

                  <button
                    type="button"
                    className="btn admin-small"
                    aria-label="ছবিটি নিচে সরান"
                    disabled={busy || !mayUpdate || working !== null || index === ordered.length - 1}
                    onClick={() => void run(`down-${image.id}`, () => moveImage(index, 1))}
                  >
                    নিচে
                  </button>

                  {!image.isPrimary && (
                    <button
                      type="button"
                      className="btn admin-small"
                      disabled={busy || !mayUpdate || working !== null}
                      onClick={() => void run(`primary-${image.id}`, () => onUpdate(image.id, { isPrimary: true }))}
                    >
                      মূল ছবি করুন
                    </button>
                  )}

                  {mayDelete ? (
                    <button
                      type="button"
                      className="btn admin-small admin-danger"
                      disabled={busy || working !== null}
                      onClick={() => {
                        if (!window.confirm('এই ছবিটি মুছে ফেলবেন?')) return;
                        void run(`delete-${image.id}`, () => onDelete(image.id));
                      }}
                    >
                      মুছে ফেলুন
                    </button>
                  ) : null}

                  {working !== null && working.includes(image.id) && <span className="admin-working">চলছে...</span>}
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
