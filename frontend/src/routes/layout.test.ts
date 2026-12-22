import { expect, test, vi } from 'vitest';

const loadSession = vi.hoisted(() => vi.fn());
vi.mock('#lib/session.js', () => ({ loadSession }));
vi.mock('$app/paths', () => ({ resolve: (path: string) => path }));

import { load } from './+layout.js';

async function redirectOf(href: string): Promise<string | undefined> {
	loadSession.mockResolvedValueOnce({ user: null, setupNeeded: false });
	try {
		await load({ url: new URL(href, 'http://localhost') } as Parameters<typeof load>[0]);
	} catch (thrown) {
		return (thrown as { location?: string }).location;
	}
}

test.each([
	['/?album_id=a', '/login?next=%2F%3Falbum_id%3Da'],
	['/review?album=X', '/login?next=%2Freview%3Falbum%3DX'],
	['/', '/login'],
	['/setup?x=1', '/login']
])('a guest opening %s is sent to %s', async (href, location) => {
	expect(await redirectOf(href)).toBe(location);
});
