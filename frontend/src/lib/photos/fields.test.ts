import { expect, test } from 'vitest';
import { addName, parseCoordinate, parsePair, placeProblem } from './fields.js';

test('a typed tag joins the list once, ignoring case and blanks', () => {
	expect(addName([], '  Holiday ')).toEqual(['Holiday']);
	expect(addName(['Holiday'], 'holiday')).toEqual(['Holiday']);
	expect(addName(['Holiday'], '   ')).toEqual(['Holiday']);
	expect(addName(['Holiday'], 'Family')).toEqual(['Holiday', 'Family']);
});

test('coordinates accept a decimal comma', () => {
	expect(parseCoordinate('48,2')).toBe(48.2);
	expect(parseCoordinate(' -7.5 ')).toBe(-7.5);
	expect(parseCoordinate('')).toBeNull();
	expect(parseCoordinate('north')).toBeNull();
});

test('latitude and longitude go together and stay in range', () => {
	expect(placeProblem('', '')).toBeNull();
	expect(placeProblem('48,2', '11.5')).toBeNull();
	expect(placeProblem('48', '')).toBe('pair');
	expect(placeProblem('', '11')).toBe('pair');
	expect(placeProblem('91', '0')).toBe('range');
	expect(placeProblem('0', '-181')).toBe('range');
	expect(placeProblem('x', '0')).toBe('range');
});

test.each([
	['51.1079, 17.0385', [51.1079, 17.0385]],
	['51.1079,17.0385', [51.1079, 17.0385]],
	['51,1079, 17,0385', [51.1079, 17.0385]],
	['51.1079;17.0385', [51.1079, 17.0385]],
	['51.1079 17.0385', [51.1079, 17.0385]],
	['(51.1079, 17.0385)', [51.1079, 17.0385]],
	['51.1079° N, 17.0385° E', [51.1079, 17.0385]],
	['33.9° S 18.4° O', [-33.9, 18.4]],
	['-33.9, -70.6', [-33.9, -70.6]],
	['51,17', null],
	['91, 10', null],
	['10, 181', null],
	[`51°06'28"N 17°02'18"E`, null],
	['Breslau', null]
])('parsePair(%s)', (text, want) => {
	const got = parsePair(text);
	expect(got && [got.latitude, got.longitude]).toEqual(want);
});
