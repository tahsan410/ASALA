import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ApiError, serverDetail } from './apiError.ts';

test("the server's own words are used as the message", () => {
  assert.equal(
    serverDetail({ detail: 'This category still holds products.' }, 'fallback'),
    'This category still holds products.',
  );
});

test('a detail that is not a string is ignored', () => {
  assert.equal(serverDetail({ detail: 42 }, 'fallback'), 'fallback');
  assert.equal(serverDetail({ detail: null }, 'fallback'), 'fallback');
  assert.equal(serverDetail({ detail: '   ' }, 'fallback'), 'fallback');
});

test('a body that is not an object falls back', () => {
  assert.equal(serverDetail(null, 'fallback'), 'fallback');
  assert.equal(serverDetail('a string', 'fallback'), 'fallback');
  assert.equal(serverDetail([{ detail: 'x' }], 'fallback'), 'fallback');
  assert.equal(serverDetail(undefined, 'fallback'), 'fallback');
});

test('the helper never invents a message when the server said nothing', () => {
  assert.equal(serverDetail({}, 'The server answered 409'), 'The server answered 409');
});

test('a refusal keeps its stable code and its body', () => {
  const error = new ApiError('http', 'This category still holds products.', 409, 'category_in_use', {
    detail: 'This category still holds products.',
    code: 'category_in_use',
  });
  assert.equal(error.status, 409);
  assert.equal(error.code, 'category_in_use');
  assert.equal(error.message, 'This category still holds products.');
});
