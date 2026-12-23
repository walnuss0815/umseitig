import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ parent }) => {
	await parent(); // the admin layout redirects non-admins first
	const { data } = await api.GET('/settings/map').catch(() => ({ data: undefined }));
	return { settings: data ?? null };
};
