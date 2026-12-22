import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ parent, depends }) => {
	await parent(); // the admin layout redirects non-admins first
	depends('app:targets');
	const { data } = await api.GET('/targets').catch(() => ({ data: undefined }));
	return { targets: data ?? [], failed: !data };
};
