import { redirect } from '@sveltejs/kit';
import { resolve } from '$app/paths';
import { setLanguage, type Language } from '#lib/i18n.js';
import { loadSession } from '#lib/session.js';
import type { LayoutLoad } from './$types';

export const ssr = false;

export const load: LayoutLoad = async ({ url }) => {
	const { user, setupNeeded } = await loadSession();
	const path = url.pathname;

	if (setupNeeded && path !== resolve('/setup')) {
		// a refused first sign-in with OIDC comes back to /login with its reason
		const reason = url.searchParams.get('oidc_error');
		redirect(
			307,
			`${resolve('/setup')}${reason ? `?oidc_error=${encodeURIComponent(reason)}` : ''}`
		);
	}
	if (!setupNeeded && !user && path !== resolve('/login')) {
		const target = path + url.search;
		const next =
			target === resolve('/') || path === resolve('/setup')
				? ''
				: `?next=${encodeURIComponent(target)}`;
		redirect(307, `${resolve('/login')}${next}`);
	}
	if (user && (path === resolve('/login') || path === resolve('/setup')))
		redirect(307, resolve('/'));

	if (user) setLanguage(user.language as Language);
	return { user };
};
