import { redirect } from '@sveltejs/kit';
import { resolve } from '$app/paths';
import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ parent, depends }) => {
	const { user } = await parent();
	if (user?.role !== 'admin' && user?.role !== 'editor') redirect(307, resolve('/'));
	depends('app:exports');
	const { data } = await api.GET('/exports').catch(() => ({ data: undefined }));
	return { runs: data ?? [], failed: !data };
};
