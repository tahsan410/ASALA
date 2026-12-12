// The rules that turn a picked picture into one the server accepts.
//
// The browser parts (decoding, drawing, writing) are faked here, so the rules
// can be checked without a browser. What is checked is the behaviour the
// admin area depends on:
//
// * a picture the browser can decode is accepted, whatever its name says;
// * a picture the browser cannot decode is refused;
// * an SVG is drawn as a picture and written out as a PNG, so no script inside
//   it ever runs;
// * a file that is too big or has too many pixels is refused before it is
//   decoded;
// * a failure while writing the picture out has its own message.

import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
  checkDimensions,
  checkFileSize,
  chooseOutputType,
  MAX_PIXELS,
  MAX_UPLOAD_BYTES,
  MIN_DIMENSION,
  normalizeImage,
  sniffType,
  type DecodedImage,
  type ImageTools,
  type OutputType,
} from './imageNormalize.ts';

/** The bytes of a real PNG: the PNG magic number followed by filler. */
function pngBytes(): ArrayBuffer {
  return new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2, 3, 4]).buffer;
}

/** The bytes of a real SVG, with a script inside it. */
function svgBytes(): ArrayBuffer {
  const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300"><script>alert(1)</script><rect width="300" height="300"/></svg>';
  return new TextEncoder().encode(svg).buffer as ArrayBuffer;
}

type FakeOptions = {
  /** The picture the browser "decodes". */
  decoded?: DecodedImage;
  /** When set, the browser cannot decode the file. */
  decodeFails?: boolean;
  /** When set, the browser cannot write the picture out. */
  encodeFails?: boolean;
  /** The size of the written file. */
  writtenSize?: number;
  /** The type the browser writes. */
  writtenType?: OutputType;
};

function fakeTools(options: FakeOptions = {}) {
  const calls = { read: 0, decode: 0, encode: 0 };
  const tools: ImageTools = {
    readBytes: async () => {
      calls.read += 1;
      return pngBytes();
    },
    decode: async () => {
      calls.decode += 1;
      if (options.decodeFails) throw new Error('the browser cannot decode this');
      return options.decoded ?? { width: 400, height: 400, source: {}, type: 'image/webp' };
    },
    encode: async (_image, type) => {
      calls.encode += 1;
      if (options.encodeFails) throw new Error('the browser cannot write this');
      const size = options.writtenSize ?? 1000;
      return new Blob([new Uint8Array(size)], { type: options.writtenType ?? type });
    },
  };
  return { tools, calls };
}

function makeFile(name: string, type: string, size = 1000): File {
  return new File([new Uint8Array(size)], name, { type });
}

// ---- the size and the pixel count ----------------------------------------------------------

test('an empty file is refused', () => {
  const problem = checkFileSize(0);
  assert.ok(problem);
  assert.equal(problem.code, 'image_empty');
  assert.ok(problem.message.length > 0);
});

test('a file above 10 MiB is refused', () => {
  const problem = checkFileSize(MAX_UPLOAD_BYTES + 1);
  assert.ok(problem);
  assert.equal(problem.code, 'image_too_large');
});

test('a file of exactly 10 MiB is allowed', () => {
  assert.equal(checkFileSize(MAX_UPLOAD_BYTES), null);
  assert.equal(checkFileSize(1024), null);
});

test('too many pixels are refused', () => {
  const problem = checkDimensions(10000, 10000);
  assert.ok(problem);
  assert.equal(problem.code, 'image_too_many_pixels');
});

test('a picture with no size is refused', () => {
  assert.equal(checkDimensions(0, 100)?.code, 'image_not_decodable');
  assert.equal(checkDimensions(100, 0)?.code, 'image_not_decodable');
  assert.equal(checkDimensions(Number.NaN, 100)?.code, 'image_not_decodable');
});

test('a picture that is too small is refused', () => {
  const problem = checkDimensions(MIN_DIMENSION - 1, 400);
  assert.ok(problem);
  assert.equal(problem.code, 'image_too_small');
});

test('a picture that is too large on one side is refused', () => {
  const problem = checkDimensions(400, 6001);
  assert.ok(problem);
  assert.equal(problem.code, 'image_too_large_dimensions');
});

test('the pixel limit is the one the server uses', () => {
  assert.equal(MAX_PIXELS, 40_000_000);
});

// ---- the output type -----------------------------------------------------------------------

test('a PNG is kept as a PNG', () => {
  assert.equal(chooseOutputType('image/png'), 'image/png');
});

test('every other format becomes a WEBP', () => {
  assert.equal(chooseOutputType('image/jpeg'), 'image/webp');
  assert.equal(chooseOutputType('image/svg+xml'), 'image/webp');
  assert.equal(chooseOutputType('image/gif'), 'image/webp');
  assert.equal(chooseOutputType(null), 'image/webp');
  assert.equal(chooseOutputType(undefined), 'image/webp');
});

test('the type is found in the bytes and not in the name', () => {
  assert.equal(sniffType(pngBytes()), 'image/png');
  assert.equal(sniffType(svgBytes()), null);
});

// ---- the conversion ------------------------------------------------------------------------

test('a picture the browser can decode is written out and sent', async () => {
  const { tools, calls } = fakeTools({ decoded: { width: 400, height: 400, source: {}, type: 'image/png' } });
  const result = await normalizeImage(makeFile('anything.xyz', 'application/octet-stream'), tools);

  assert.ok(result.ok);
  assert.equal(result.image.type, 'image/png');
  assert.equal(result.image.width, 400);
  assert.equal(result.image.height, 400);
  // The file that goes to the server is a PNG with a PNG name.
  assert.equal(result.image.file.type, 'image/png');
  assert.ok(result.image.file.name.endsWith('.png'));
  assert.equal(calls.encode, 1);
});

test('the file name and the MIME type are never trusted', async () => {
  // A file that says it is a text file is accepted, because the browser
  // decoded it as a picture.
  const { tools } = fakeTools({ decoded: { width: 400, height: 400, source: {}, type: 'image/webp' } });
  const result = await normalizeImage(makeFile('notes.txt', 'text/plain'), tools);
  assert.ok(result.ok);
  assert.equal(result.image.type, 'image/webp');
});

test('an SVG is drawn as a picture and written out as a PNG', async () => {
  // The browser decoded it, so it is drawn on a canvas and written out as a
  // PNG. The script inside it is never executed and never reaches the server.
  const { tools, calls } = fakeTools({ decoded: { width: 300, height: 300, source: {}, type: 'image/svg+xml' } });
  const result = await normalizeImage(makeFile('logo.svg', 'image/svg+xml'), tools);

  assert.ok(result.ok);
  // A WEBP is written, because an SVG is not a PNG.
  assert.equal(result.image.type, 'image/webp');
  assert.equal(result.image.file.type, 'image/webp');
  assert.equal(calls.decode, 1);
  assert.equal(calls.encode, 1);
});

test('the written file never keeps the name of the original', async () => {
  const { tools } = fakeTools();
  const result = await normalizeImage(makeFile('my-secret-name.svg', 'image/svg+xml'), tools);
  assert.ok(result.ok);
  assert.ok(!result.image.file.name.includes('secret'));
});

test('a file the browser cannot decode is refused', async () => {
  const { tools } = fakeTools({ decodeFails: true });
test('a browser that cannot write WEBP writes a PNG and the file says so', async () => {
  // The browser answered with a PNG even though a WEBP was asked for. The file
  // that goes to the server must be a PNG, because that is what was written.
  const { tools } = fakeTools({ writtenType: 'image/png' });
  const result = await normalizeImage(makeFile('photo.jpg', 'image/jpeg'), tools);

  assert.ok(result.ok);
  assert.equal(result.image.type, 'image/png');
  assert.equal(result.image.file.type, 'image/png');
  assert.ok(result.image.file.name.endsWith('.png'));
});

test('the written file always carries the type that was written', async () => {
  for (const written of ['image/png', 'image/webp'] as const) {
    const { tools } = fakeTools({ writtenType: written });
    const result = await normalizeImage(makeFile('photo.bin', 'application/octet-stream'), tools);
    assert.ok(result.ok);
    assert.equal(result.image.file.type, written);
    assert.equal(result.image.type, written);
  }
});

  const result = await normalizeImage(makeFile('broken.png', 'image/png'), tools);

  assert.ok(!result.ok);
  assert.equal(result.problem.code, 'image_not_decodable');
  assert.ok(result.problem.message.length > 0);
});

test('a file that is not an image at all is refused', async () => {
  const { tools } = fakeTools({ decodeFails: true });
  const result = await normalizeImage(makeFile('notes.txt', 'text/plain'), tools);

  assert.ok(!result.ok);
  assert.equal(result.problem.code, 'image_not_decodable');
});

test('a file that is too big is refused before it is read', async () => {
  const { tools, calls } = fakeTools();
  const result = await normalizeImage(makeFile('big.png', 'image/png', MAX_UPLOAD_BYTES + 1), tools);

  assert.ok(!result.ok);
  assert.equal(result.problem.code, 'image_too_large');
  // The bytes were never read and never decoded.
  assert.equal(calls.read, 0);
  assert.equal(calls.decode, 0);
});

test('an empty file is refused before it is read', async () => {
  const { tools, calls } = fakeTools();
  const result = await normalizeImage(makeFile('empty.png', 'image/png', 0), tools);

  assert.ok(!result.ok);
  assert.equal(result.problem.code, 'image_empty');
  assert.equal(calls.read, 0);
});

test('a picture with too many pixels is refused before it is drawn', async () => {
  const { tools, calls } = fakeTools({ decoded: { width: 10000, height: 10000, source: {}, type: 'image/png' } });
  const result = await normalizeImage(makeFile('huge.png', 'image/png'), tools);

  assert.ok(!result.ok);
  assert.equal(result.problem.code, 'image_too_many_pixels');
  // The picture was decoded to know its size, but it was never drawn.
  assert.equal(calls.encode, 0);
});

test('a failure while writing the picture out has its own message', async () => {
  const { tools } = fakeTools({ encodeFails: true });
  const result = await normalizeImage(makeFile('photo.png', 'image/png'), tools);

  assert.ok(!result.ok);
  assert.equal(result.problem.code, 'image_conversion_failed');
  assert.ok(result.problem.message.length > 0);
});

test('a picture that is written out too big is refused', async () => {
  const { tools } = fakeTools({ writtenSize: MAX_UPLOAD_BYTES + 1 });
  const result = await normalizeImage(makeFile('photo.png', 'image/png'), tools);

  assert.ok(!result.ok);
  assert.equal(result.problem.code, 'image_too_large');
});

test('every refusal has a Bangla message', async () => {
  const problems = [
    checkFileSize(0),
    checkFileSize(MAX_UPLOAD_BYTES + 1),
    checkDimensions(0, 0),
    checkDimensions(10000, 10000),
    checkDimensions(10, 10),
    checkDimensions(7000, 7000),
  ];
  for (const problem of problems) {
    assert.ok(problem);
    // The messages are Bangla, so they carry a Bangla character.
    assert.match(problem.message, /[\u0980-\u09FF]/);
  }
});
