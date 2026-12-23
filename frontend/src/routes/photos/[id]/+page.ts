import { error } from '@sveltejs/kit';
import { api } from '#lib/api/client.js';
import { parseQuery, queryString } from '#lib/photos/query.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async ({ params, url, parent }) => {
	const { user } = await parent();
	const editor = user?.role === 'admin' || user?.role === 'editor';
	const filters = parseQuery(url.searchParams);

	const [photo, albums, tags] = await Promise.all([
		api.GET('/photos/{photo_id}', { params: { path: { photo_id: params.id } } }),
		editor ? api.GET('/albums').catch(() => null) : null,
		editor ? api.GET('/tags').catch(() => null) : null
	]);
	if (!photo.data) error([404, 422].includes(photo.response.status) ? 404 : 500);

	// Not awaited: the page is usable before the neighbours are known.
	const neighbours = api
		.GET('/photos/{photo_id}/neighbours', {
			params: { path: { photo_id: params.id }, query: filters }
		})
		.then(({ data }) => data ?? null)
		.catch(() => null);

	return {
		photo: photo.data,
		albums: albums?.data ?? [],
		tags: tags?.data ?? [],
		neighbours,
		query: queryString(filters)
	};
};
