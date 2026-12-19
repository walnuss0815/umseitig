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

// What the export routes, the runs and the targets of the backend answer or store (export/*.py).
const EXPORT_CODES = `album_not_found api_key_required disk_full exiftool_failed exiftool_missing
export_busy export_dir_missing folder_not_writable folder_outside_export_dir folder_write_failed
internal_error invalid_payload invalid_settings metadata_check_failed name_pattern_mismatch
name_taken name_too_long no_free_name no_key_for_folder not_found nothing_to_export
nothing_to_retry nothing_to_send permission_denied photo_gone photo_not_found photos_not_found
render_failed render_timeout source_missing target_disabled target_in_use target_key_unreadable
target_not_found target_type_unavailable timeout too_many_attempts too_many_photos
unexpected_error unknown_placeholder`.split(/\s+/);

test('every code of the export API has a text', () => {
	for (const code of EXPORT_CODES) expect(codeText(code), code).not.toBe(code);
});

test('a code nobody translated is shown as it is', () => {
	expect(codeText('immich_something')).toBe('immich_something');
});
