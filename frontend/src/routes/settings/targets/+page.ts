import { redirect } from '@sveltejs/kit';
import { resolve } from '$app/paths';
import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ parent, depends }) => {
	const { user } = await parent();
	if (user?.role !== 'admin') redirect(307, resolve('/settings'));
	depends('app:targets');
	const { data } = await api.GET('/targets').catch(() => ({ data: undefined }));
	return { targets: data ?? [], failed: !data };
};
