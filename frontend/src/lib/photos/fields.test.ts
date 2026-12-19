import { expect, test } from 'vitest';
import { addName, parseCoordinate, placeProblem } from './fields.js';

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
