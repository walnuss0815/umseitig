import { expect, test } from 'vitest';
import { DEFAULT_PATTERN, patternExample, patternProblem } from './targets.js';

test('the default pattern and common variants are fine', () => {
	expect(patternProblem(DEFAULT_PATTERN)).toBeNull();
	expect(patternProblem('{album}_{number}.JPG')).toBeNull();
	expect(patternProblem('Photo {number}.jpg')).toBeNull();
});

test('a pattern needs one number, known placeholders and a .jpg name', () => {
	expect(patternProblem('{date}.jpg')).toBe('number');
	expect(patternProblem('{number}_{number}.jpg')).toBe('number');
	expect(patternProblem('{year}_{number}.jpg')).toBe('placeholders');
	expect(patternProblem('{number}.png')).toBe('extension');
	expect(patternProblem('a/{number}.jpg')).toBe('extension');
	expect(patternProblem('a:{number}.jpg')).toBe('characters');
	expect(patternProblem(' {number}.jpg')).toBe('characters');
	expect(patternProblem('a..{number}.jpg')).toBe('characters');
	expect(patternProblem(`${'a'.repeat(100)}{number}.jpg`)).toBe('length');
});

test('the example fills the placeholders', () => {
	expect(patternExample(DEFAULT_PATTERN, 'Lake')).toBe('1974-06-01_001.jpg');
	expect(patternExample('{album}-{number}.jpg', 'Lake')).toBe('Lake-001.jpg');
	expect(patternExample('{x}{number}.jpg', 'Lake')).toBe('{x}001.jpg');
});
