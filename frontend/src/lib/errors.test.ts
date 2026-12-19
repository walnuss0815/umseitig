import { expect, test } from 'vitest';
import { errorText, USERNAME_PATTERN } from './errors.js';
import { m } from './paraglide/messages.js';

const unprocessable = new Response(null, { status: 422 });

test('a 422 on username explains the username format', () => {
	const error = {
		detail: [{ loc: ['body', 'username'], msg: 'x', type: 'string_pattern_mismatch' }]
	};
	expect(errorText(error, unprocessable)).toBe(m.field_username_hint());
});

test('a 422 on the password says how long it must be', () => {
	const error = { detail: [{ loc: ['body', 'password'], msg: 'x', type: 'string_too_short' }] };
	expect(errorText(error, unprocessable)).toBe(m.error_password_short());
	const renamed = {
		detail: [{ loc: ['body', 'new_password'], msg: 'x', type: 'string_too_short' }]
	};
	expect(errorText(renamed, unprocessable)).toBe(m.error_password_short());
});

test('a 422 on another field stays the generic validation text', () => {
	const error = {
		detail: [{ loc: ['body', 'album_name'], msg: 'x', type: 'string_too_short' }]
	};
	expect(errorText(error, unprocessable)).toBe(m.error_validation());
	expect(m.error_validation()).not.toMatch(/8|Passw/);
});

test('the username pattern matches the backend rule', () => {
	const pattern = new RegExp(`^(?:${USERNAME_PATTERN})$`, 'v');
	expect(pattern.test('anna_k-1')).toBe(true);
	for (const bad of ['Anna', 'a b', '', 'a'.repeat(33)]) expect(pattern.test(bad)).toBe(false);
});
