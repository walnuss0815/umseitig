import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

// The album, and the choices of the bulk dialogs; a failed request leaves its part empty.
export const load: PageLoad = async ({ params, depends }) => {
	depends('app:album');
	const [album, albums, tags] = await Promise.all([
		api.GET('/albums/{album_id}', { params: { path: { album_id: params.id } } }).catch(() => null),
		api.GET('/albums').catch(() => null),
		api.GET('/tags').catch(() => null)
	]);
	return {
		album: album?.data ?? null,
		// an id that is no UUID is as good as an unknown one
		missing: album?.response.status === 404 || album?.response.status === 422,
		albums: albums?.data ?? [],
		tags: tags?.data ?? []
	};
};
