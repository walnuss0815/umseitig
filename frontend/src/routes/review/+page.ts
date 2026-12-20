import { redirect } from '@sveltejs/kit';
import { resolve } from '$app/paths';
import type { PageLoad } from './$types';

// Reviewing is for editors; the album is optional (without it the whole library is reviewed).
export const load: PageLoad = async ({ parent, url }) => {
	const { user } = await parent();
	if (user?.role !== 'admin' && user?.role !== 'editor') redirect(307, resolve('/'));
	return { albumId: url.searchParams.get('album') };
};
