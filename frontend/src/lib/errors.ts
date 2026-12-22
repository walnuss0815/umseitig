import { m } from '#lib/paraglide/messages.js';

type Message = (params: { seconds: string }) => string;

// Mirrors USERNAME_RE in the backend (auth/passwords.py).
export const USERNAME_PATTERN = '[a-z0-9_\\-]{1,32}';

// Maps an API error response ({"detail": "<code>"} or a 422 list) to its localized `error_<code>` text.
export function errorText(error: unknown, response: Response): string {
	const detail = (error as { detail?: unknown } | undefined)?.detail;
	if (response.status === 422 && Array.isArray(detail) && detail.some(isUsernameError)) {
		return m.field_username_hint();
	}
	if (response.status === 422 && Array.isArray(detail) && detail.some(isPasswordError)) {
		return m.error_password_short();
	}
	// a 422 is a field validation list or a code (a rejected date); a code nobody translated is
	// still a validation problem
	// a 413 without a code comes from a proxy in front of the app, which answers with its own page;
	// the app's own 413 is the limit of all files of one upload together
	let code = response.status === 422 && Array.isArray(detail) ? 'validation' : detail;
	if (response.status === 413)
		code = typeof detail === 'string' ? 'upload_too_large' : 'body_too_large';
	const messages = m as unknown as Record<string, Message | undefined>;
	const message =
		(typeof code === 'string' && messages[`error_${code}`]) ||
		(response.status === 422 ? m.error_validation : m.error_unknown);
	return message({ seconds: response.headers.get('Retry-After') ?? '' });
}

// The text of a stored error code (a failed export item, the reason a run waits, a failed
// connection test); a code nobody translated is shown as it is.
export function codeText(code: string): string {
	// Immich's other refusals come as `immich_http_<status>`, a failed album step as `immich_album_<reason>`
	const key = code.replace(/^(immich_http|immich_album)_.+$/, '$1');
	const message = (m as unknown as Record<string, Message | undefined>)[`error_${key}`];
	return message ? message({ seconds: '' }) : code;
}

// The text for `/login?oidc_error=<code>`; a code nobody translated is a generic error.
export function oidcErrorText(code: string): string {
	const message = (m as unknown as Record<string, Message | undefined>)[`oidc_error_${code}`];
	return (message ?? m.error_unknown)({ seconds: '' });
}

function isUsernameError(item: unknown): boolean {
	return (item as { loc?: unknown[] } | null)?.loc?.includes('username') === true;
}

// `password` on create and setup, `new_password` on a change.
function isPasswordError(item: unknown): boolean {
	return (
		(item as { loc?: unknown[] } | null)?.loc?.some(
			(part) => part === 'password' || part === 'new_password'
		) === true
	);
}
