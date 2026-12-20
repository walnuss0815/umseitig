import { api } from '#lib/api/client.js';

// How many pairs wait for a decision, for the badge of the navigation; null while unknown.
export const duplicates = $state<{ open: number | null }>({ open: null });

export async function refreshOpenCount() {
	try {
		const { data } = await api.GET('/duplicates', { params: { query: { limit: 1 } } });
		duplicates.open = data?.open_count ?? null;
	} catch {
		duplicates.open = null;
	}
}
