import { expect, test } from 'vitest';
import {
	cleanSubfolder,
	DEFAULT_PATTERN,
	patternExample,
	patternProblem,
	sanitize
} from './targets.js';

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
	expect(patternProblem(`${'ä'.repeat(45)}{number}.jpg`)).toBe('length'); // 57 characters, 102 bytes
});

test('the example fills the placeholders', () => {
	expect(patternExample(DEFAULT_PATTERN, 'Lake')).toBe('1974-06-01_001.jpg');
	expect(patternExample('{album}-{number}.jpg', 'Lake')).toBe('Lake-001.jpg');
	expect(patternExample('{x}{number}.jpg', 'Lake')).toBe('{x}001.jpg');
});

test('a pattern must be in normalised form, as the backend wants it', () => {
	// "e" and a combining accent: the same letter as one character, but not the same text
	expect(patternProblem('caf\u0065\u0301_{number}.jpg')).toBe('characters');
	expect(patternProblem('caf\u00e9_{number}.jpg')).toBeNull();
});

test('a name part is cleaned like the backend does', () => {
	expect(sanitize('a/b:c')).toBe('a_b_c');
	expect(sanitize('..hidden..')).toBe('_hidden_');
	expect(sanitize(' . ')).toBe('_');
	expect(sanitize('caf\u0065\u0301')).toBe('caf\u00e9');
	expect(new TextEncoder().encode(sanitize('ä'.repeat(100))).length).toBeLessThanOrEqual(150);
	expect(sanitize('ä'.repeat(100))).not.toContain('\uFFFD');
});

test('a subfolder is relative, without .., and cleaned part by part', () => {
	expect(cleanSubfolder('')).toBe('');
	expect(cleanSubfolder('photos/family')).toBe('photos/family');
	expect(cleanSubfolder('photos\\family//./x')).toBe('photos/family/x');
	expect(cleanSubfolder('a:b/ c ')).toBe('a_b/c');
	expect(cleanSubfolder('/etc')).toBeNull();
	expect(cleanSubfolder('\\share')).toBeNull();
	expect(cleanSubfolder('a/../b')).toBeNull();
	expect(cleanSubfolder('a..b')).toBe('a_b');
});
