import { expect, test } from 'vitest';
import { navItems } from './nav.js';

const routes = (role: 'viewer' | 'editor' | 'admin', phone = false) =>
	navItems(role)
		.filter((item) => !phone || item.phone)
		.map((item) => item.route);

test('every role gets its entries, in the sidebar order', () => {
	expect(routes('viewer')).toEqual(['/', '/albums', '/tags', '/places', '/settings']);
	expect(routes('editor')).toEqual([
		'/',
		'/albums',
		'/tags',
		'/places',
		'/review',
		'/import',
		'/exports',
		'/duplicates',
		'/trash',
		'/settings'
	]);
	expect(routes('admin')).toEqual(routes('editor'));
});
test('the phone bar keeps Photos, Albums and Review; the rest is under More', () => {
	expect(routes('viewer', true)).toEqual(['/', '/albums']);
	expect(routes('editor', true)).toEqual(['/', '/albums', '/review']);
});
test('Review and Duplicates carry their badges', () => {
	const badges = Object.fromEntries(navItems('editor').map((i) => [i.route, i.badge]));
	expect(badges['/review']).toBe('review');
	expect(badges['/duplicates']).toBe('duplicates');
});
