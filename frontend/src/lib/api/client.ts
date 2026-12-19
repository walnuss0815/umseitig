import createClient from 'openapi-fetch';
import type { components, paths } from './schema';

export const api = createClient<paths>({
	baseUrl: '/api/v1',
	credentials: 'same-origin',
	headers: { 'X-Umseitig': '1' }
});

export type UserOut = components['schemas']['UserOut'];
export type SessionOut = components['schemas']['SessionOut'];
export type SideOut = components['schemas']['SideOut'];
export type PairOut = components['schemas']['PairOut'];
export type LoadOut = components['schemas']['LoadOut'];
export type CheckOut = components['schemas']['CheckOut'];
export type BulkItem = components['schemas']['BulkPhoto'] | components['schemas']['BulkSide'];
