import { expect, test, vi } from 'vitest';
import { m } from '#lib/paraglide/messages.js';

const get = vi.hoisted(() => vi.fn());
vi.mock('#lib/api/client.js', () => ({ api: { GET: get } }));

import { load } from './+page.js';

test('folder errors show by their code, the backend text only without one', async () => {
	get.mockImplementation((path: string) =>
		Promise.resolve({
			data:
				path === '/import/status'
					? {
							folder_errors: { anna: 'folder is not readable', ben: 'old text' },
							folder_error_codes: { anna: 'not_readable' }
						}
					: []
		})
	);

	const result = (await load({} as Parameters<typeof load>[0])) as {
		folderErrors: { folder: string; text: string }[];
	};

	expect(result.folderErrors).toEqual([
		{ folder: 'anna', text: m.failure_not_readable() },
		{ folder: 'ben', text: 'old text' }
	]);
});
