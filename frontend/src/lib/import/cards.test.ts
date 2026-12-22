import { expect, test } from 'vitest';
import type { CheckOut } from '#lib/api/client.js';
import { checkCount } from './cards.js';

const p = { photo_id: 'p', version: 1 };
const s = { id: 's' };
const w = { code: 'x' };

test('the badge counts every card of the check page', () => {
	expect(checkCount(null)).toBe(0);
	expect(
		checkCount({
			sessions: [
				{
					loads: [
						{ pairs: [p, p], waiting_backs: [s] },
						{ pairs: [p], waiting_backs: [] }
					]
				}
			],
			unsessioned: { waiting_backs: [s, s], warnings: [w] }
		} as unknown as CheckOut)
	).toBe(6);
});
