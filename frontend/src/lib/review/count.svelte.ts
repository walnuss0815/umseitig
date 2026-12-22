import { api } from '#lib/api/client.js';
import { openCount } from '#lib/openCount.svelte.js';

// How many photos wait for a review, for the badge of the navigation; null while unknown.
const count = openCount(async () => (await api.GET('/suggestions/count')).data?.open_count ?? null);

export const reviewCount = count.state;
export const refreshReviewCount = count.refresh;
