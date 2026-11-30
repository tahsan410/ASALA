import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { cached, clearCache, invalidate } from './cache.ts';

beforeEach(() => clearCache());

test('identical requests in flight share one call', async () => {
  let calls = 0;
  const load = () => new Promise<number>((resolve) => setTimeout(() => resolve(++calls), 10));
  const [a, b] = await Promise.all([cached('k', load), cached('k', load)]);
  assert.equal(calls, 1);
  assert.equal(a, b);
});

test('a successful answer is reused, different keys are separate', async () => {
  let calls = 0;
  const load = async () => ++calls;
  assert.equal(await cached('a', load), 1);
  assert.equal(await cached('a', load), 1);
  assert.equal(await cached('b', load), 2);
});

test('a failed request is not reused', async () => {
  let calls = 0;
  const load = async () => {
    calls += 1;
    if (calls === 1) throw new Error('boom');
    return 'ok';
  };
  await assert.rejects(cached('k', load), /boom/);
  assert.equal(await cached('k', load), 'ok');
  assert.equal(calls, 2);
});

test('invalidate forces a new call', async () => {
  let calls = 0;
  const load = async () => ++calls;
  await cached('k', load);
  invalidate('k');
  assert.equal(await cached('k', load), 2);
});
