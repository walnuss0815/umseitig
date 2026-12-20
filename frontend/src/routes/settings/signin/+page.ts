import { redirect } from '@sveltejs/kit';
import { resolve } from '$app/paths';
import { api } from '#lib/api/client.js';
import { loadAuthConfig } from '#lib/authConfig.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ parent, depends }) => {
	const { user } = await parent();
	if (user?.role !== 'admin') redirect(307, resolve('/settings'));
	depends('app:signin');
	const [{ data }, config] = await Promise.all([
		api.GET('/settings/auth').catch(() => ({ data: undefined })),
		loadAuthConfig()
	]);
	return { settings: data ?? null, buttonLabel: config.button_label };
};
