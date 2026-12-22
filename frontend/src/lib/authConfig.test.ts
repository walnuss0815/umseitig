import { expect, test } from 'vitest';
import { oidcStartUrl, safeNext } from './authConfig.js';

test('a same-origin path with its query string is kept', () => {
	expect(safeNext('/review?album=X&a=b')).toBe('/review?album=X&a=b');
});

test('a hash is kept', () => {
	expect(safeNext('/p?a=1#h')).toBe('/p?a=1#h');
});

test.each([
	null,
	'',
	'https://evil.test/',
	'//evil.test/',
	'/\\evil.test',
	'/a\nb',
	'javascript:alert(1)',
	'\\\\evil'
])('safeNext sends %j to the start page', (next) => {
	expect(safeNext(next)).toBe('/');
});

test('the sign-in link returns to a same-origin path', () => {
	expect(oidcStartUrl('/albums/1?x=2')).toBe(
		'/api/v1/auth/oidc/start?return_to=%2Falbums%2F1%3Fx%3D2'
	);
});

test.each([
	null,
	'',
	'https://evil.test/',
	'//evil.test/',
	'albums',
	'/\\evil.test',
	'/a\\b',
	'/a\nb',
	'/a\u007fb'
])('the sign-in link ignores %j', (next) => {
	expect(oidcStartUrl(next)).toBe('/api/v1/auth/oidc/start?return_to=%2F');
});
