import { expect, test } from 'vitest';
import { oidcStartUrl } from './authConfig.js';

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
