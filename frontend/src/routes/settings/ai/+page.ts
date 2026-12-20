import { redirect } from '@sveltejs/kit';
import { resolve } from '$app/paths';
import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ parent, depends }) => {
	const { user } = await parent();
	if (user?.role !== 'admin') redirect(307, resolve('/settings'));
	depends('app:ai');
	const [one, two, settings] = await Promise.all([
		api.GET('/ai/readers/{slot}', { params: { path: { slot: 'reader_1' } } }).catch(() => null),
		api.GET('/ai/readers/{slot}', { params: { path: { slot: 'reader_2' } } }).catch(() => null),
		api.GET('/ai/settings').catch(() => null)
	]);
	return {
		readers: one?.data && two?.data ? [one.data, two.data] : null,
		settings: settings?.data ?? null
	};
};
