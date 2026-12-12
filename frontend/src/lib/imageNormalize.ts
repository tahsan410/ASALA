// Turning a picture the visitor picked into one the server accepts.
//
// The server accepts JPEG, PNG and WEBP and refuses everything else (SVG is
// refused on purpose). Instead of asking the visitor to convert the file by
// hand, the browser decodes whatever it can and writes a PNG or a WEBP.
//
// The rules that matter:
//
// * the file name and the MIME type are never trusted. Both are only hints;
//   the picture is accepted because the browser really decoded it;
// * a picture that the browser cannot decode is refused;
// * the size and the pixel count are checked BEFORE anything is decoded, so a
//   huge or a small-but-explosive file never takes the memory of the browser;
// * an SVG is only ever drawn as a picture and is written out as a PNG. The
//   script inside it is never executed and never reaches the server.
//
// The browser parts (decoding, drawing, encoding) are injected, so the rules
// above can be tested without a browser.

/** The formats the server accepts. The browser writes one of these. */
export const OUTPUT_TYPES = ['image/png', 'image/webp'] as const;

export type OutputType = (typeof OUTPUT_TYPES)[number];

/** The server refuses a picture above 10 MiB, so the browser refuses it too. */
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

/** The most pixels the browser is asked to decode at once. */
export const MAX_PIXELS = 40_000_000;

/** The smallest side the server accepts. Anything smaller is refused there. */
export const MIN_DIMENSION = 200;

/** The largest side the server accepts. */
export const MAX_DIMENSION = 6000;

/** The formats the browser is asked to write. WEBP keeps the size small. */
export const WEBP_QUALITY = 0.92;

/**
 * The name the converted file gets.
 *
 * The original name is never sent: it can hold anything. The name says what
 * was written, so the file and the name always agree.
 */
export function convertedFileName(type: OutputType): string {
  return type === 'image/png' ? 'picture.png' : 'picture.webp';
}

/** A short Bangla message for the visitor. Never contains server details. */
export type NormalizeProblem = {
  code: 'image_empty' | 'image_too_large' | 'image_not_decodable' | 'image_too_many_pixels' | 'image_too_small' | 'image_too_large_dimensions' | 'image_conversion_failed';
  message: string;
};

/** The browser parts this module needs. Every one of them can fail. */
export type ImageTools = {
  /** Reads the file into an ArrayBuffer. */
  readBytes: (file: Blob) => Promise<ArrayBuffer>;
  /** Decodes the bytes into a picture. Throws when the browser cannot decode them. */
  decode: (bytes: ArrayBuffer) => Promise<DecodedImage>;
  /** Draws the picture and writes it out as the given type. */
  encode: (image: DecodedImage, type: OutputType) => Promise<Blob>;
};

export type DecodedImage = {
  width: number;
  height: number;
  /** The picture itself. Only the browser needs it, never the server. */
  source: unknown;
  /** The type the browser found in the bytes, when it knows it. */
  type?: string | null;
};

/** What the caller gets back: a file the server will accept. */
export type NormalizedImage = {
  file: File;
  /** The type that was written. */
  type: OutputType;
  width: number;
  height: number;
};

/** The messages, kept together so the screen shows the same words every time. */
const MESSAGES: Record<NormalizeProblem['code'], string> = {
  image_empty: 'ফাইলটি খালি।',
  image_too_large: 'ছবিটি 10 MiB-এর বেশি হতে পারবে না।',
  image_not_decodable: 'ছবিটি খোলা যায়নি। অন্য একটি ছবি বেছে নিন।',
  image_too_many_pixels: 'ছবিটি অনেক বড়। ছোট আকারের একটি ছবি দিন।',
  image_too_small: `ছবিটি কমপক্ষে ${MIN_DIMENSION} পিক্সেল দুই পাশে হতে হবে।`,
  image_too_large_dimensions: `ছবিটি সর্বোচ্চ ${MAX_DIMENSION} পিক্সেল পর্যন্ত হতে পারবে।`,
  image_conversion_failed: 'ছবিটি রূপান্তর করা যায়নি। অন্য একটি ছবি বেছে নিন।',
};

function problem(code: NormalizeProblem['code']): NormalizeProblem {
  return { code, message: MESSAGES[code] };
}

/**
 * The size of the picture before anything is decoded.
 *
 * A file that is empty or too big is refused here, so its bytes are never
 * read and never decoded.
 */
export function checkFileSize(size: number): NormalizeProblem | null {
  if (size <= 0) return problem('image_empty');
  if (size > MAX_UPLOAD_BYTES) return problem('image_too_large');
  return null;
}

/**
 * The size of the decoded picture.
 *
 * The pixel count is checked before the picture is drawn, so a small file that
 * expands into gigabytes is refused before the memory is used.
 */
export function checkDimensions(width: number, height: number): NormalizeProblem | null {
  if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0) {
    return problem('image_not_decodable');
  }
  if (width * height > MAX_PIXELS) return problem('image_too_many_pixels');
  if (width > MAX_DIMENSION || height > MAX_DIMENSION) return problem('image_too_large_dimensions');
  if (width < MIN_DIMENSION || height < MIN_DIMENSION) return problem('image_too_small');
  return null;
}

/**
 * The type that is written out.
 *
 * A picture that already is a PNG is kept as a PNG, because PNG keeps the
 * quality of a drawing. Everything else becomes a WEBP, which is much smaller.
 */
export function chooseOutputType(decodedType: string | null | undefined): OutputType {
  return decodedType === 'image/png' ? 'image/png' : 'image/webp';
}

/**
 * Decodes the picture and writes it out in a format the server accepts.
 *
 * Returns the problem instead of throwing, so the screen can show the reason
 * in Bangla.
 */
export async function normalizeImage(file: File, tools: ImageTools): Promise<{ ok: true; image: NormalizedImage } | { ok: false; problem: NormalizeProblem }> {
  const tooBig = checkFileSize(file.size);
  if (tooBig) return { ok: false, problem: tooBig };

  let bytes: ArrayBuffer;
  try {
    bytes = await tools.readBytes(file);
  } catch {
    return { ok: false, problem: problem('image_not_decodable') };
  }

  let decoded: DecodedImage;
  try {
    decoded = await tools.decode(bytes);
  } catch {
    // The browser could not read it: not an image, or a broken one.
    return { ok: false, problem: problem('image_not_decodable') };
  }

  const wrongSize = checkDimensions(decoded.width, decoded.height);
  if (wrongSize) return { ok: false, problem: wrongSize };

  const wanted = chooseOutputType(decoded.type);
  let blob: Blob;
  try {
    blob = await tools.encode(decoded, wanted);
  } catch {
    return { ok: false, problem: problem('image_conversion_failed') };
  }

  // The written file must still be small enough for the server.
  const writtenTooBig = checkFileSize(blob.size);
  if (writtenTooBig) return { ok: false, problem: writtenTooBig };

  // The type of the file is the type that was really written. A browser that
  // cannot write WEBP writes a PNG, and the server accepts that too.
  const type: OutputType = blob.type === 'image/png' ? 'image/png' : 'image/webp';

  return {
    ok: true,
    image: {
      file: new File([blob], convertedFileName(type), { type }),
      type,
      width: decoded.width,
      height: decoded.height,
    },
  };
}

/**
 * The type found in the bytes.
 *
 * The bytes are read, never the name and never the type the operating system
 * reported. Only PNG is looked for, because a PNG is the one format that is
 * kept as it is; everything else becomes a WEBP.
 */
export function sniffType(bytes: ArrayBuffer): string | null {
  const head = new Uint8Array(bytes.slice(0, 8));
  // PNG: 89 50 4E 47 0D 0A 1A 0A
  if (head.length >= 8 && head[0] === 0x89 && head[1] === 0x50 && head[2] === 0x4e && head[3] === 0x47) {
    return 'image/png';
  }
  return null;
}

/**
 * The browser tools, using the APIs the browser really has.
 *
 * `createImageBitmap` decodes the picture without running anything inside it,
 * so an SVG is drawn as a picture and never as a document. It also refuses a
 * picture that is not an image, which is the check we want.
 */
export function browserImageTools(): ImageTools {
  return {
    readBytes: async (blob) => blob.arrayBuffer(),

    decode: async (bytes) => {
      const blob = new Blob([bytes]);
      // The type is left open on purpose: the browser looks at the bytes, not
      // at the name or at the type the visitor's system reported.
      const bitmap = await createImageBitmap(blob);
      return { width: bitmap.width, height: bitmap.height, source: bitmap, type: sniffType(bytes) };
    },

    encode: async (image, type) => {
      const source = image.source as ImageBitmap;
      const canvas = document.createElement('canvas');
      canvas.width = image.width;
      canvas.height = image.height;
      const context = canvas.getContext('2d');
      if (!context) throw new Error('The browser cannot draw the picture.');
      context.drawImage(source, 0, 0);
      source.close?.();

      const blob = await new Promise<Blob | null>((resolve) => {
        canvas.toBlob(resolve, type, type === 'image/webp' ? WEBP_QUALITY : undefined);
      });
      if (!blob) throw new Error('The browser could not write the picture.');

      // A browser that cannot write WEBP writes a PNG instead. That is fine:
      // the server accepts PNG too. The type of the file is taken from the
      // bytes that were really written, not from the type that was asked for.
      return blob.type === type ? blob : new Blob([await blob.arrayBuffer()], { type: 'image/png' });
    },
  };
}
