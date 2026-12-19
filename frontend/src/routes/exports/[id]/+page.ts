import { redirect } from '@sveltejs/kit';
import { resolve } from '$app/paths';
import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ params, parent, depends }) => {
	const { user } = await parent();
	if (user?.role !== 'admin' && user?.role !== 'editor') redirect(307, resolve('/'));
	depends('app:export-run');
	const found = await api
		.GET('/exports/{run_id}', { params: { path: { run_id: params.id } } })
		.catch(() => null);
	return {
		run: found?.data ?? null,
		// an id that is no UUID is as good as an unknown one
		missing: found?.response.status === 404 || found?.response.status === 422
	};
};
