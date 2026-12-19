import { expect, test } from 'vitest';
import { codeText, errorText, USERNAME_PATTERN } from './errors.js';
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

test('a 422 with a translated code gives its text, with an unknown code the validation text', () => {
	expect(errorText({ detail: 'future' }, unprocessable)).toBe(m.error_future());
	expect(errorText({ detail: 'something_new' }, unprocessable)).toBe(m.error_validation());
	expect(errorText({ detail: 'something_new' }, new Response(null, { status: 400 }))).toBe(
		m.error_unknown()
	);
});

test('the username pattern matches the backend rule', () => {
	const pattern = new RegExp(`^(?:${USERNAME_PATTERN})$`, 'v');
	expect(pattern.test('anna_k-1')).toBe(true);
	for (const bad of ['Anna', 'a b', '', 'a'.repeat(33)]) expect(pattern.test(bad)).toBe(false);
});

test('the reasons Immich gives are shown with one text', () => {
	expect(codeText('immich_http_404')).toBe(codeText('immich_http'));
	expect(codeText('immich_album_no_permission')).toBe(codeText('immich_album'));
	expect(codeText('immich_http')).not.toBe('immich_http');
});

test('a code nobody translated is shown as it is', () => {
	expect(codeText('immich_something')).toBe('immich_something');
});
