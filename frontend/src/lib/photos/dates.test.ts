import { expect, test } from 'vitest';
import type { ParsedDate } from '#lib/api/client.js';
import { m } from '#lib/paraglide/messages.js';
import { dateErrorText, describeDate, formatDate, isoDay, storedReading } from './dates.js';

const parsed = (patch: Partial<ParsedDate>): ParsedDate => ({
	approximate: false,
	end: null,
	error: null,
	precision: 'day',
	suggestion: null,
	text: '14.6.74',
	value: '1974-06-14T12:00:00',
	...patch
});

test('every precision reads the way people say it, the day before the month', () => {
	const day = '1974-06-01T00:00:00';
	expect(formatDate(day, 'day')).toBe('1 June 1974');
	expect(formatDate(day, 'day', true)).toBe('1 June 1974, approximate');
	expect(formatDate(day, 'season', true)).toBe('Summer 1974, approximate');
	expect(formatDate('1974-12-01T00:00:00', 'season')).toBe('Winter 1974');
	expect(formatDate(day, 'month')).toBe('June 1974');
	expect(formatDate('1974-01-01T00:00:00', 'year')).toBe('1974');
	expect(formatDate('1974-01-01T00:00:00', 'year', false, '1976-12-31T00:00:00')).toBe('1974–1976');
	expect(formatDate('1970-01-01T00:00:00', 'decade')).toBe('The 1970s');
	expect(formatDate('1974-06-01T14:30:00', 'minute')).toMatch(/1 June 1974.*14:30/);
});

test('a calendar day does not move with the time zone', () => {
	expect(formatDate('1974-06-14T23:30:00', 'day')).toBe('14 June 1974');
	expect(formatDate('1974-06-01T00:00:00', 'day', false, null, 'de')).toBe('1. Juni 1974');
});

test('the interpretation names the input and marks guesses', () => {
	expect(describeDate(parsed({}))).toBe('14.6.74 → 14 June 1974');
	expect(
		describeDate(
			parsed({
				text: 'Summer 74',
				value: '1974-06-01T12:00:00',
				precision: 'season',
				approximate: true
			})
		)
	).toBe('Summer 74 → Summer 1974, approximate');
});

test('there is nothing to say about an error or an empty result', () => {
	expect(describeDate(parsed({ error: 'future', value: null, precision: null }))).toBeNull();
	expect(describeDate(parsed({ value: null }))).toBeNull();
});

test('a suggestion becomes an unambiguous text', () => {
	expect(isoDay('1974-05-13T12:00:00')).toBe('1974-05-13');
});

test('a saved date is read back without asking the server', () => {
	const photo = {
		date_text: 'Sommer 74',
		date_value: '1974-06-01T12:00:00',
		date_precision: 'season',
		date_approximate: true
	};
	expect(describeDate(storedReading(photo)!)).toBe('Sommer 74 → Summer 1974, approximate');
	expect(storedReading({ ...photo, date_value: null })).toBeNull();
});

test('a part of the day is shown with its day', () => {
	expect(formatDate('1974-06-14T19:00:00', 'part_of_day', false, null, 'en')).toBe(
		'14 June 1974, evening'
	);
	expect(formatDate('1974-06-14T09:00:00', 'part_of_day', false, null, 'de')).toBe(
		'14. Juni 1974, morgens'
	);
	expect(formatDate('1974-06-14T15:00:00', 'part_of_day', false, null, 'en')).toBe(
		'14 June 1974, afternoon'
	);
	expect(formatDate('1974-06-14T22:00:00', 'part_of_day', true, null, 'en')).toBe(
		'14 June 1974, night, approximate'
	);
	// an hour that is no fixed part is shown as a time
	expect(formatDate('1974-06-14T11:00:00', 'part_of_day', false, null, 'en')).toMatch(/11:00/);
});

test('noon is an exact time', () => {
	expect(formatDate('1974-06-14T12:00:00', 'minute', false, null, 'en')).toContain('12:00');
});

test('a part of the day without a day has its own reason', () => {
	expect(dateErrorText('part_of_day_needs_day')).toBe(m.error_part_of_day_needs_day());
});
