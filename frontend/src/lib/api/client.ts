import createClient from 'openapi-fetch';
import type { components, paths } from './schema';

export const api = createClient<paths>({
	baseUrl: '/api/v1',
	credentials: 'same-origin',
	headers: { 'X-Umseitig': '1' }
});

export type UserOut = components['schemas']['UserOut'];
