import { beforeEach, expect, test, vi } from 'vitest';

const get = vi.hoisted(() => vi.fn());
vi.mock('#lib/api/client.js', () => ({ api: { GET: get } }));

import { loadSession } from './session.js';

const answer = (status: number, data?: unknown) => ({ data, response: { status } });

beforeEach(() => get.mockReset());

test('a signed-in user is returned', async () => {
	get.mockResolvedValueOnce(answer(200, { id: 'u' }));
	expect(await loadSession()).toEqual({ user: { id: 'u' }, setupNeeded: false });
});

test('a 401 means nobody is logged in', async () => {
	get.mockResolvedValueOnce(answer(401)).mockResolvedValueOnce(answer(200, { needed: true }));
	expect(await loadSession()).toEqual({ user: null, setupNeeded: true });
});

test('a backend hiccup is an error, not a logout', async () => {
	get.mockResolvedValueOnce(answer(502));
	await expect(loadSession()).rejects.toMatchObject({ status: 502 });
	expect(get).toHaveBeenCalledOnce();
});
