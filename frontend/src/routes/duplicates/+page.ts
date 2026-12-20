import { redirect } from '@sveltejs/kit';
import { resolve } from '$app/paths';
import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ parent, depends }) => {
	const { user } = await parent();
	if (user?.role !== 'admin' && user?.role !== 'editor') redirect(307, resolve('/'));
	depends('app:duplicates');
	const { data } = await api
		.GET('/duplicates', { params: { query: { limit: 50 } } })
		.catch(() => ({ data: undefined }));
	return {
		items: data?.items ?? [],
		next: data?.next_cursor ?? null,
		open: data?.open_count ?? 0,
		failed: !data
	};
};
