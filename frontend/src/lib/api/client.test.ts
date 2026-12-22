import { afterEach, expect, test, vi } from 'vitest';

afterEach(() => vi.unstubAllGlobals());

// Node rejects relative URLs that browsers resolve against the page origin.
function stubFetch(status: number, body: unknown, pathname = '/import/check', search = '') {
	vi.resetModules(); // the client keeps the fetch it was created with
	const fetchMock = vi.fn(() => Promise.resolve(Response.json(body, { status })));
	vi.stubGlobal('fetch', fetchMock);
	const assign = vi.fn();
	vi.stubGlobal('location', { pathname, search, assign });
	const NodeRequest = Request;
	vi.stubGlobal(
		'Request',
		class extends NodeRequest {
			constructor(input: RequestInfo | URL, init?: RequestInit) {
				super(typeof input === 'string' ? new URL(input, 'http://localhost') : input, init);
			}
		}
	);
	return { fetchMock, assign };
}

test('api sends the CSRF header and same-origin credentials to /api/v1', async () => {
	const { fetchMock } = stubFetch(200, {});

	const { api } = await import('./client');
	await api.GET('/users/me');

	expect(fetchMock).toHaveBeenCalledOnce();
	const request = (fetchMock.mock.calls[0] as unknown as [Request])[0];
	expect(new URL(request.url).pathname).toBe('/api/v1/users/me');
	expect(request.headers.get('X-Umseitig')).toBe('1');
	expect(request.credentials).toBe('same-origin');
});

test('a lost login sends the user to the login page and back', async () => {
	const { assign } = stubFetch(401, { detail: 'not_authenticated' }, '/import/sessions/abc');

	const { api } = await import('./client');
	await api.GET('/albums');

	expect(assign).toHaveBeenCalledWith('/login?next=%2Fimport%2Fsessions%2Fabc');
});

test('a lost login keeps the query string', async () => {
	const { assign } = stubFetch(401, { detail: 'not_authenticated' }, '/review', '?album=X');

	const { api } = await import('./client');
	await api.GET('/albums');

	expect(assign).toHaveBeenCalledWith('/login?next=%2Freview%3Falbum%3DX');
});

test('a wrong password or the session check is not a lost login', async () => {
	const { assign } = stubFetch(401, { detail: 'invalid_credentials' });

	const { api } = await import('./client');
	await api.POST('/auth/login', { body: { username: 'a', password: 'b' } });
	await api.GET('/users/me');

	expect(assign).not.toHaveBeenCalled();
});

test('a lost login on /users/me is only expected for the session check', async () => {
	const { assign } = stubFetch(401, { detail: 'not_authenticated' }, '/settings');

	const { api } = await import('./client');
	await api.PATCH('/users/me', { body: { display_name: 'A' } });

	expect(assign).toHaveBeenCalledWith('/login?next=%2Fsettings');
});
