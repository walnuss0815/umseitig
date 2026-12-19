import { error } from '@sveltejs/kit';
import { api } from '#lib/api/client.js';
import { filterParams, findNeighbours } from '#lib/photo/neighbours.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ params, url, parent }) => {
	const { user } = await parent();
	const editor = user?.role === 'admin' || user?.role === 'editor';
	const filters = filterParams(url.searchParams);

	const [photo, albums, tags] = await Promise.all([
		api.GET('/photos/{photo_id}', { params: { path: { photo_id: params.id } } }),
		editor ? api.GET('/albums').catch(() => null) : null,
		editor ? api.GET('/tags').catch(() => null) : null
	]);
	if (!photo.data) error(photo.response.status === 404 ? 404 : 500);

	// Not awaited: the page is usable before the neighbours are known.
	const neighbours = findNeighbours(async (cursor) => {
		const { data } = await api.GET('/photos', {
			params: {
				query: {
					limit: 500,
					...(cursor ? { cursor } : {}),
					...(filters.get('album_id') ? { album_id: filters.get('album_id')! } : {}),
					...(filters.get('tag_id') ? { tag_id: filters.get('tag_id')! } : {}),
					undated: filters.get('undated') === 'true',
					crop_check: filters.get('crop_check') === 'true'
				}
			}
		});
		return data ?? null;
	}, params.id).catch(() => null);

	return {
		photo: photo.data,
		albums: albums?.data ?? [],
		tags: tags?.data ?? [],
		neighbours,
		query: filters.size > 0 ? `?${filters}` : ''
	};
};
