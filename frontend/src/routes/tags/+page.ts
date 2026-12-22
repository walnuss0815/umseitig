import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ depends }) => {
	depends('app:tags');
	const { data } = await api.GET('/tags').catch(() => ({ data: undefined }));
	return { tags: data ?? [], failed: !data };
};
