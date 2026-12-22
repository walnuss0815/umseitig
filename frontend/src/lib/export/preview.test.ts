import { expect, test } from 'vitest';
import { m } from '#lib/paraglide/messages.js';
import { tagText } from './preview.js';

test('tag values are shown as text', () => {
	expect(tagText('Holiday, Beach')).toBe('Holiday, Beach');
	expect(tagText('48.1')).toBe('48.1');
	expect(tagText('')).toBe(m.photopage_none());
	expect(tagText('<b>x</b>')).toBe('<b>x</b>'); // shown as text, never as markup
});
