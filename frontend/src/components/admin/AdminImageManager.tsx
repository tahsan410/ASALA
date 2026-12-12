// The picture manager of one product.
//
// What it does: shows the pictures, takes a new one, changes the text and the
// order, makes one the main picture and removes one.
//
// The server checks every file again. The checks here are a courtesy, so the
// visitor does not wait for a round trip to learn that a file is an SVG.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { toApiError } from '../../lib/apiError.ts';
import { ACCEPTED_IMAGE_EXTENSIONS, acceptedImageType, checkUploadSize } from '../../lib/adminApi.ts';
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
    const type = acceptedImageType(file);
    if (!type) {
      setProblem('শুধু JPEG, PNG বা WEBP ছবি দেওয়া যাবে। SVG দেওয়া যাবে না।');
      return;
    }
    const tooBig = checkUploadSize(file.size);
    if (tooBig) {
      setProblem(tooBig);
      return;
    }
    await run('upload', async () => {
      await onUpload(file, altText.trim() === '' ? null : altText.trim());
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
            accept={ACCEPTED_IMAGE_EXTENSIONS}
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
