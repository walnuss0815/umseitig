import createClient from 'openapi-fetch';
import type { components, paths } from './schema';

export const api = createClient<paths>({
	baseUrl: '/api/v1',
	credentials: 'same-origin',
	headers: { 'X-Umseitig': '1' }
});

// A login lost in another tab or by an admin: go to the login page and come back afterwards.
// The login itself and the session check in the root layout answer 401 on purpose.
api.use({
	onResponse({ request, response }) {
		const path = new URL(request.url).pathname;
		if (response.status === 401 && !/\/(auth\/login|users\/me)$/.test(path)) {
			location.assign(`/login?next=${encodeURIComponent(location.pathname)}`);
		}
	}
});

export type UserOut = components['schemas']['UserOut'];
export type SessionOut = components['schemas']['SessionOut'];
export type SideOut = components['schemas']['SideOut'];
export type PairOut = components['schemas']['PairOut'];
export type LoadOut = components['schemas']['LoadOut'];
export type CheckOut = components['schemas']['CheckOut'];
export type BulkItem = components['schemas']['BulkPhoto'] | components['schemas']['BulkSide'];
