import { api } from '#lib/api/client.js';
import { failureText } from '#lib/import/labels.js';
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
		folderErrors: Object.entries(status.data?.folder_errors ?? {}).map(([folder, error]) => {
			// A plain text, or a code with its text once the backend sends one (not in the types yet).
			const value = error as string | { code?: string | null; message?: string };
			const [code, text] = typeof value === 'string' ? [null, value] : [value.code, value.message];
			return { folder, text: failureText(code, text) };
		})
	};
};
