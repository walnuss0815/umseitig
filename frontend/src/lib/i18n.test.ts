import { readFileSync } from 'node:fs';
import { expect, test } from 'vitest';

function load(locale: string): Record<string, string> {
	const path = new URL(`../../messages/${locale}.json`, import.meta.url);
	return JSON.parse(readFileSync(path, 'utf8')) as Record<string, string>;
}

test('de and en have the same keys', () => {
	const de = load('de');
	const en = load('en');
	const keys = (messages: Record<string, string>) =>
		Object.keys(messages)
			.filter((key) => key !== '$schema')
			.sort();

	expect(keys(de)).toEqual(keys(en));
	expect(keys(en).length).toBeGreaterThan(0);
	for (const messages of [de, en]) {
		for (const key of keys(messages)) {
			expect(messages[key], key).not.toBe('');
		}
	}
});
