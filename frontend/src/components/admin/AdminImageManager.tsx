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

export type AdminImageManagerProps = {
  productId: string;
  images: AdminImage[];
  onUpload: (file: File, altText: string | null) => Promise<void>;
  onUpdate: (imageId: string, change: { altText?: string | null; sortOrder?: number; isPrimary?: boolean }) => Promise<void>;
  onDelete: (imageId: string) => Promise<void>;
  busy?: boolean;
};

export function AdminImageManager({ productId, images, onUpload, onUpdate, onDelete, busy = false }: AdminImageManagerProps) {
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
    () => [...images].sort((a, b) => Number(b.isPrimary) - Number(a.isPrimary) || a.sortOrder - b.sortOrder),
    [images],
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

  const handleFile = async (file: File | null) => {
    if (!file) return;
    setProblem(null);
    await run('upload', async () => {
      // The browser decodes the picture and writes it out as a PNG or a WEBP.
      // A file name or a MIME type is never trusted: the picture is used only
      // because the browser really decoded it. An SVG is drawn as a picture and
      // is written out as a PNG, so no script inside it ever runs.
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

  return (
    <div className="admin-images">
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
            onChange={(event) => {
              void handleFile(event.target.files?.[0] ?? null);
            }}
          />
        </div>

        {problem && (
          <p className="admin-error" role="alert">
            {problem}
          </p>
        )}
      </form>

      {ordered.length === 0 ? (
        <p className="admin-empty">এই পণ্যের এখনো কোনো ছবি নেই।</p>
      ) : (
        <ul className="admin-image-list">
          {ordered.map((image) => (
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
                    onBlur={(event) => {
                      const next = event.target.value.trim();
                      if (next === (image.altText ?? '')) return;
                      void run(`alt-${image.id}`, () => onUpdate(image.id, { altText: next === '' ? null : next }));
                    }}
                  />
                </label>

                <div className="admin-image-actions">
                  {!image.isPrimary && (
                    <button
                      type="button"
                      className="btn admin-small"
                      disabled={busy || working !== null}
                      onClick={() => void run(`primary-${image.id}`, () => onUpdate(image.id, { isPrimary: true }))}
                    >
                      মূল ছবি করুন
                    </button>
                  )}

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
