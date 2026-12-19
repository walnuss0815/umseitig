import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

// The choices of the filter bar; a failed request leaves its filter empty.
export const load: PageLoad = async ({ depends }) => {
	depends('app:photo-filters');
	const [albums, tags] = await Promise.all([
		api.GET('/albums').catch(() => null),
		api.GET('/tags').catch(() => null)
	]);
	return { albums: albums?.data ?? [], tags: tags?.data ?? [] };
};
