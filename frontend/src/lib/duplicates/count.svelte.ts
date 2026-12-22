import { api } from '#lib/api/client.js';
import { openCount, THROTTLE_MS } from '#lib/openCount.svelte.js';

// How many pairs wait for a decision, for the badge of the navigation; null while unknown.
const count = openCount(async () => (await api.GET('/duplicates/count')).data?.open_count ?? null);

export const duplicates = count.state;
export const refreshOpenCount = count.refresh;
export const setOpenCount = count.set;
export { THROTTLE_MS };
