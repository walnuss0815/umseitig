import { redirect } from '@sveltejs/kit';
import { resolve } from '$app/paths';
import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ parent, depends }) => {
	const { user } = await parent();
	if (user?.role !== 'admin' && user?.role !== 'editor') redirect(307, resolve('/settings'));
	depends('app:tags');
	const { data } = await api.GET('/tags').catch(() => ({ data: undefined }));
	return { tags: data ?? [], failed: !data };
};
