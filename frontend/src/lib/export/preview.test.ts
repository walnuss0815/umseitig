import { expect, test } from 'vitest';
import { m } from '#lib/paraglide/messages.js';
import { momentText, tagText } from './preview.js';

test('tag values are shown as text', () => {
	expect(tagText('Holiday, Beach')).toBe('Holiday, Beach');
	expect(tagText('48.1')).toBe('48.1');
	expect(tagText('')).toBe(m.photopage_none());
	expect(tagText('<b>x</b>')).toBe('<b>x</b>'); // shown as text, never as markup
});

test('a time sent to Immich is shown in the language, in UTC', () => {
	expect(momentText('1974-06-14T12:30:00Z', 'en')).toBe('14 Jun 1974, 12:30:00 UTC');
	expect(momentText('1974-06-14T12:30:00', 'de')).toMatch(/^14\. Juni? 1974, 12:30:00 UTC$/);
	expect(momentText('1974-06-14T14:30:00+02:00', 'en')).toBe('14 Jun 1974, 12:30:00 UTC');
	expect(momentText('not a time', 'en')).toBe('not a time');
});
