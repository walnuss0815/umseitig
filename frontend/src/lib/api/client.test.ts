import { expect, test, vi } from 'vitest';

test('api sends the CSRF header and same-origin credentials to /api/v1', async () => {
	const fetchMock = vi.fn(() => Promise.resolve(Response.json({})));
	vi.stubGlobal('fetch', fetchMock);
	// Node rejects relative URLs that browsers resolve against the page origin.
	const NodeRequest = Request;
	vi.stubGlobal(
		'Request',
		class extends NodeRequest {
			constructor(input: RequestInfo | URL, init?: RequestInit) {
				super(typeof input === 'string' ? new URL(input, 'http://localhost') : input, init);
			}
		}
	);

	const { api } = await import('./client');
	await api.GET('/users/me');

	expect(fetchMock).toHaveBeenCalledOnce();
	const request = (fetchMock.mock.calls[0] as unknown as [Request])[0];
	expect(new URL(request.url).pathname).toBe('/api/v1/users/me');
	expect(request.headers.get('X-Umseitig')).toBe('1');
	expect(request.credentials).toBe('same-origin');
});
