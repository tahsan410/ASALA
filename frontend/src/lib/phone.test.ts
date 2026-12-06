import assert from 'node:assert/strict';
import { test } from 'node:test';
import { maskPhone, normalizeBdPhone } from './phone.ts';

// The same cases are tested in backend/tests/test_checkout_rules.py: both sides must agree.
const GOOD = ['01712345678', '017-1234-5678', '017 1234 5678', '+8801712345678', '8801712345678', '008801712345678', '+880 1712-345678', '(017) 12345678', '০১৭১২৩৪৫৬৭৮', '+৮৮০১৭১২৩৪৫৬৭৮', '  01712345678  '];
const BAD = ['', '123', '0171234567', '017123456789', '01212345678', '01012345678', '+8801212345678', '+8811712345678', '+88017123456789', 'abc', '01712-34567x', '+1 202 555 0100', '0171234567a', '+8801712345678 extra'];

test('every accepted spelling becomes +8801712345678', () => {
  for (const raw of GOOD) assert.equal(normalizeBdPhone(raw), '+8801712345678', raw);
});

test('every mobile operator prefix is accepted', () => {
  for (const op of ['013', '014', '015', '016', '017', '018', '019']) assert.equal(normalizeBdPhone(`${op}12345678`), `+880${op.slice(1)}12345678`);
});

test('anything else is refused', () => {
  for (const raw of BAD) assert.equal(normalizeBdPhone(raw), null, raw);
});

test('mask hides the middle digits', () => {
  assert.equal(maskPhone('+8801712345678'), '+88017•••••678');
});
