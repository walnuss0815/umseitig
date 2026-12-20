import { expect, test } from 'vitest';
import { m } from '#lib/paraglide/messages.js';
import { DEFAULT_TEMPLATE, unknownPlaceholderText } from './template.js';

test('the default template has every placeholder on a line of its own', () => {
	expect(DEFAULT_TEMPLATE).toBe('{own_description}\n{back_text}\n{names}\n{caption}\n{date_note}');
});

test('an unknown placeholder is named, from the preview and from the save', () => {
	expect(unknownPlaceholderText({ detail: 'unknown_placeholder', placeholders: ['x'] })).toBe(
		m.export_unknown_placeholder({ names: 'x' })
	);
	expect(unknownPlaceholderText({ detail: 'unknown_placeholder', placeholders: ['x', 'y'] })).toBe(
		m.export_unknown_placeholder({ names: 'x, y' })
	);
});

test('other refusals are not this one', () => {
	expect(unknownPlaceholderText({ detail: 'not_found' })).toBeNull();
	expect(unknownPlaceholderText(undefined)).toBeNull();
});
