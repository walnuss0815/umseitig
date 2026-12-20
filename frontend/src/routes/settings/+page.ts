import { api } from '#lib/api/client.js';
import { loadAuthConfig } from '#lib/authConfig.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ parent }) => {
	const { user } = await parent();
	const auth = await loadAuthConfig();
	if (user?.role !== 'admin') return { warnings: [], localLogin: auth.local_login };
	const { data } = await api.GET('/settings/auth').catch(() => ({ data: undefined }));
	return { warnings: data?.warnings ?? [], localLogin: auth.local_login };
};
