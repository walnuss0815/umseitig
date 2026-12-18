import { api } from '#lib/api/client.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async () => {
	const albums = await api.GET('/albums');
	return { albums: albums.data ?? [] };
};
