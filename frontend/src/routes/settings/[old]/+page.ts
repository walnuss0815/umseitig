import { error, redirect } from '@sveltejs/kit';
import { resolve } from '$app/paths';
import type { PageLoad } from './$types';

// Where the pages that used to be under /settings went; old bookmarks still work.
const MOVED: Record<string, (() => string) | undefined> = {
	users: () => resolve('/admin/users'),
	targets: () => resolve('/admin/targets'),
	export: () => resolve('/admin/export'),
	ai: () => resolve('/admin/ai'),
	signin: () => resolve('/admin/signin'),
	tags: () => resolve('/tags')
};

export const load: PageLoad = ({ params }) => {
	const to = MOVED[params.old];
	if (!to) error(404);
	redirect(307, to());
};
