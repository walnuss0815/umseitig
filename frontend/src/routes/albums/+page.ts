import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ depends }) => {
	depends('app:albums');
	// a failed request shows as an empty list with a note
	const { data } = await api.GET('/albums').catch(() => ({ data: undefined }));
	return { albums: data ?? [], failed: !data };
};
