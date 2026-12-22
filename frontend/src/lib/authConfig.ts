import { api, type AuthConfig } from '#lib/api/client.js';

// Without an answer the password form stays usable, so a failing config call cannot lock anyone out.
export async function loadAuthConfig(): Promise<AuthConfig> {
	const { data } = await api.GET('/auth/config').catch(() => ({ data: undefined }));
	return data ?? { oidc_enabled: false, button_label: '', local_login: true };
}

// The backend accepts only such paths too (no `//`, `\`, control characters); anything else goes
// back to the start page.
// eslint-disable-next-line no-control-regex
const UNSAFE = /[\\\x00-\x1f\x7f]/;

export function safeNext(next: string | null): string {
	return next?.startsWith('/') && !next.startsWith('//') && !UNSAFE.test(next) ? next : '/';
}

export function oidcStartUrl(next: string | null): string {
	return `/api/v1/auth/oidc/start?return_to=${encodeURIComponent(safeNext(next))}`;
}
