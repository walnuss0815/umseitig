import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async () => {
	const [albums, sessions, status] = await Promise.all([
		api.GET('/albums'),
		api.GET('/sessions', { params: { query: { state: 'active,stopping,checking' } } }),
		api.GET('/import/status')
	]);
	return {
		albums: albums.data ?? [],
		sessions: sessions.data ?? [],
		folderErrors: Object.entries(status.data?.folder_errors ?? {})
	};
};
