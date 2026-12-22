import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ parent }) => {
	await parent(); // the admin layout redirects non-admins first
	const { data } = await api.GET('/users');
	return { users: data ?? [] };
};
