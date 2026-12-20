import { api, type AuthConfig } from '#lib/api/client.js';

// Without an answer the password form stays usable, so a failing config call cannot lock anyone out.
export async function loadAuthConfig(): Promise<AuthConfig> {
	const { data } = await api.GET('/auth/config').catch(() => ({ data: undefined }));
	return data ?? { oidc_enabled: false, button_label: '', local_login: true };
}

// The backend accepts only same-origin paths too; anything else goes back to the start page.
export function oidcStartUrl(next: string | null): string {
	const target = next?.startsWith('/') && !next.startsWith('//') ? next : '/';
	return `/api/v1/auth/oidc/start?return_to=${encodeURIComponent(target)}`;
}
