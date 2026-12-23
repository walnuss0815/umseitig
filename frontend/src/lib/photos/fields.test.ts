import { expect, test } from 'vitest';
import {
	addName,
	parseCoordinate,
	parsePair,
	placeProblem,
	requiredCoordinates
} from './fields.js';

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
	['Breslau', null],
	['Terminal 2 15', null],
	['+51.1, +17.0', [51.1, 17.0]],
	['N 51.1, E 17.0', [51.1, 17.0]],
	['S 33.9 O 18.4', [-33.9, 18.4]],
	['S33.9, W70.6', [-33.9, -70.6]],
	['51.1º N, 17.0º E', [51.1, 17.0]],
	['\u221233.9, \u221270.6', [-33.9, -70.6]],
	['-51 N, 17 E', null],
	['51 N, -17 E', null],
	['N -51, 17 E', null],
	['N 51 N, 17 E', null],
	['51 E, 17 N', null]
])('parsePair(%s)', (text, want) => {
	const got = parsePair(text);
	expect(got && [got.latitude, got.longitude]).toEqual(want);
});

test('a long or padded text is refused fast', () => {
	const start = performance.now();
	expect(parsePair(`51.1,${' '.repeat(20000)}17.0`)).toBeNull();
	expect(performance.now() - start).toBeLessThan(50);
});

test('a place that needs coordinates refuses blank ones instead of reading them as 0', () => {
	expect(requiredCoordinates('48,2', ' 11.5 ')).toEqual({ latitude: 48.2, longitude: 11.5 });
	expect(requiredCoordinates('0', '0')).toEqual({ latitude: 0, longitude: 0 });
	expect(requiredCoordinates('  ', ' ')).toBeNull();
	expect(requiredCoordinates('', '')).toBeNull();
	expect(requiredCoordinates('48', ' ')).toBeNull();
	expect(requiredCoordinates('91', '0')).toBeNull();
});
