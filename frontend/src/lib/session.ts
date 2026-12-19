import { error } from '@sveltejs/kit';
import { api, type UserOut } from '#lib/api/client.js';

export async function loadSession(): Promise<{ user: UserOut | null; setupNeeded: boolean }> {
	const me = await api.GET('/users/me');
	if (me.data) return { user: me.data, setupNeeded: false };
	// Only a 401 is "not logged in"; a restarting backend must not look like a logout.
	if (me.response.status !== 401) error(me.response.status);
	const setup = await api.GET('/setup');
	return { user: null, setupNeeded: setup.data?.needed ?? false };
}
