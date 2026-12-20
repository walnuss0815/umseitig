import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ parent }) => {
	const { user } = await parent();
	if (user?.role !== 'admin') return { warnings: [] };
	const { data } = await api.GET('/settings/auth').catch(() => ({ data: undefined }));
	return { warnings: data?.warnings ?? [] };
};
