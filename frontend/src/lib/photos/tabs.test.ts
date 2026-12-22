import { expect, test } from 'vitest';
import { tabFrom, tabHash } from './tabs.js';

test('the hash picks a tab the person may see, else the details', () => {
	expect(tabFrom('#history', true)).toBe('history');
	expect(tabFrom('#quality', true)).toBe('quality');
	expect(tabFrom('', true)).toBe('details');
	expect(tabFrom('#foo', true)).toBe('details');
	expect(tabFrom('#history', false)).toBe('details');
	expect(tabFrom('#quality', false)).toBe('details');
	expect(tabHash('details')).toBe('');
	expect(tabHash('history')).toBe('#history');
});
