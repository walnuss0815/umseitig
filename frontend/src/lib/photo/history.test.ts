import { expect, test } from 'vitest';
import { m } from '#lib/paraglide/messages.js';
import { describeValue, fieldLabel } from './history.js';

const albums = new Map([['a1', 'Summer']]);

test('empty values read as "none"', () => {
	for (const value of [null, '', undefined]) {
		expect(describeValue('caption', value, albums)).toBe(m.photopage_none());
	}
});

test('a date shows the text and what it was understood as', () => {
	const date = { value: '1974-06-01T12:00:00', precision: 'season', text: 'Sommer 74' };
	expect(describeValue('date', date, albums)).toBe('Sommer 74 → 1 June 1974');
	expect(describeValue('date', { value: null, text: '13.5.' }, albums)).toBe('13.5.');
	expect(describeValue('date', { value: null, text: null }, albums)).toBe(m.photopage_none());
});

test('place, tags, albums and sides', () => {
	expect(describeValue('place', { name: 'Eibsee', latitude: 47.5, longitude: 11 }, albums)).toBe(
		'Eibsee · 47.5, 11'
	);
	expect(describeValue('place', { name: null, latitude: null, longitude: null }, albums)).toBe(
		m.photopage_none()
	);
	expect(describeValue('tags', ['a', 'b'], albums)).toBe('a, b');
	expect(describeValue('albums', ['a1', 'gone'], albums)).toBe('Summer, gone');
	expect(describeValue('front.rotation', 90, albums)).toBe('90°');
	expect(describeValue('front.rotation', 0, albums)).toBe('0°');
	expect(describeValue('back.crop', [[0, 0]], albums)).toBe(m.photopage_crop_set());
	expect(describeValue('back.crop', null, albums)).toBe(m.photopage_none());
});

test('every field of the history has a label, unknown ones show their name', () => {
	expect(fieldLabel('front.crop')).toBe(m.photopage_change_front_crop());
	expect(fieldLabel('whatever')).toBe('whatever');
});
