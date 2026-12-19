import { redirect } from '@sveltejs/kit';
import { resolve } from '$app/paths';
import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ parent }) => {
	const { user } = await parent();
	if (user?.role !== 'admin') redirect(307, resolve('/settings'));
	const { data } = await api.GET('/settings/export').catch(() => ({ data: undefined }));
	return { settings: data ?? null };
};
