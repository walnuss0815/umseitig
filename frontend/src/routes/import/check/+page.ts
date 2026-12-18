import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ depends }) => {
	depends('app:import-check');
	const result = await api.GET('/import/check').catch(() => null);
	return { check: result?.data ?? null };
};
