import { expect, test } from 'vitest';
import { m } from '#lib/paraglide/messages.js';
import { failureText } from './labels.js';

const CODES = [
	'unsupported_type',
	'heic_unsupported',
	'too_large',
	'too_many_pixels',
	'password_protected',
	'unreadable',
	'no_pages',
	'disappeared',
	'empty_file',
	'never_readable',
	'import_failed_repeatedly',
	'decode_timeout',
	'read_error',
	'internal_error',
	'not_writable',
	'not_readable'
];

test('every failure code has its own text, never the backend text', () => {
	const texts = CODES.map((code) => failureText(code, 'raw backend text'));
	for (const text of texts) {
		expect(text).not.toBe('raw backend text');
		expect(text).not.toBe(m.failure_unknown());
	}
	expect(new Set(texts).size).toBe(CODES.length);
});

test('an unknown code falls back to the generic text', () => {
	expect(failureText('from_the_future', 'raw backend text')).toBe(m.failure_unknown());
});

test('an unknown code can bring its own generic text', () => {
	expect(failureText('from_the_future', 'raw', () => 'own generic')).toBe('own generic');
	expect(failureText('too_large', 'raw', () => 'own generic')).toBe(m.failure_too_large());
});

test('the backend text shows only when there is no code', () => {
	expect(failureText(null, 'raw backend text')).toBe('raw backend text');
	expect(failureText(undefined, 'raw backend text')).toBe('raw backend text');
	expect(failureText(null, null)).toBe('');
});
