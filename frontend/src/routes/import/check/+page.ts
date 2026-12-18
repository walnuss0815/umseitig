import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ depends }) => {
	depends('app:import-check');
	const { data } = await api.GET('/import/check');
	return { check: data ?? { sessions: [], unsessioned: { waiting_backs: [], warnings: [] } } };
};
