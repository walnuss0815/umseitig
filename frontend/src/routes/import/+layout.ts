import { redirect } from '@sveltejs/kit';
import { resolve } from '$app/paths';
import { api } from '#lib/api/client.js';
import type { LayoutLoad } from './$types';

export const load: LayoutLoad = async ({ parent, depends, url }) => {
	const { user } = await parent();
	if (user?.role !== 'admin' && user?.role !== 'editor') redirect(307, resolve('/'));
	depends('app:import-check');
	// read on purpose: the check is asked again for every page of the import, so the tab's number is
	// as fresh as the page the person comes from
	void url.pathname;
	const result = await api.GET('/import/check').catch(() => null);
	return { check: result?.data ?? null };
};
