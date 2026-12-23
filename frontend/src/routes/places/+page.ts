import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ depends }) => {
	depends('app:places');
	const { data } = await api.GET('/custom-places').catch(() => ({ data: undefined }));
	return { places: data ?? [], failed: !data };
};
