import { afterEach, expect, test, vi } from 'vitest';
import { loadPairingMode, modeOptions, savePairingMode } from './pairingMode.js';

const store = (initial: Record<string, string> = {}) => {
	const data = { ...initial };
	vi.stubGlobal('localStorage', {
		getItem: (key: string) => data[key] ?? null,
		setItem: (key: string, value: string) => void (data[key] = value)
	});
	return data;
};

afterEach(() => vi.unstubAllGlobals());

test('falls back to scan order', () => {
	store();
	expect(loadPairingMode()).toBe('scan_order');
});

test('remembers the saved mode', () => {
	const data = store();
	savePairingMode('two_page');
	expect(data['umseitig.pairingMode']).toBe('two_page');
	expect(loadPairingMode()).toBe('two_page');
});

test('ignores an unknown value', () => {
	store({ 'umseitig.pairingMode': 'sideways' });
	expect(loadPairingMode()).toBe('scan_order');
});

test('survives missing or broken storage', () => {
	expect(loadPairingMode()).toBe('scan_order');
	expect(() => savePairingMode('two_page')).not.toThrow();
	vi.stubGlobal('localStorage', {
		getItem: () => {
			throw new Error('denied');
		},
		setItem: () => {
			throw new Error('denied');
		}
	});
	expect(loadPairingMode()).toBe('scan_order');
	expect(() => savePairingMode('fronts_only')).not.toThrow();
});

test('offers every mode once, in the order of the start form', () => {
	expect(modeOptions().map((option) => option.value)).toEqual([
		'two_page',
		'scan_order',
		'fronts_only'
	]);
	expect(modeOptions().every((option) => option.label !== '')).toBe(true);
});
