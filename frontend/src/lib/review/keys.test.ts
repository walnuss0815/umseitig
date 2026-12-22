import { expect, test } from 'vitest';
import { KEYS, editorAction, isEditable, keysOf, reviewAction, type KeyInput } from './keys.js';

const press = (key: string, extra: Partial<KeyInput> = {}): KeyInput => ({
	key,
	code: '',
	shiftKey: false,
	ctrlKey: false,
	metaKey: false,
	altKey: false,
	editable: false,
	...extra
});

test('letters and arrows move along the queue and decide a photo', () => {
	expect(reviewAction(press('a'))).toEqual({ type: 'accept_all' });
	expect(reviewAction(press('A', { shiftKey: true }))).toEqual({ type: 'accept_all' });
	expect(reviewAction(press('i'))).toEqual({ type: 'ignore_all' });
	expect(reviewAction(press('e'))).toEqual({ type: 'edit' });
	expect(reviewAction(press('j'))).toEqual({ type: 'next' });
	expect(reviewAction(press('ArrowRight'))).toEqual({ type: 'next' });
	expect(reviewAction(press('k'))).toEqual({ type: 'previous' });
	expect(reviewAction(press('ArrowLeft'))).toEqual({ type: 'previous' });
	expect(reviewAction(press('Escape'))).toEqual({ type: 'leave' });
	expect(reviewAction(press('?', { shiftKey: true }))).toEqual({ type: 'help' });
});

test('the digits 1 to 9 accept the numbered suggestion, Shift ignores it', () => {
	expect(reviewAction(press('3', { code: 'Digit3' }))).toEqual({ type: 'accept', n: 3 });
	expect(reviewAction(press('7', { code: 'Numpad7' }))).toEqual({ type: 'accept', n: 7 });
	// Shift changes `key` ("#"), the position of the key says which number it is
	expect(reviewAction(press('#', { code: 'Digit3', shiftKey: true }))).toEqual({
		type: 'ignore',
		n: 3
	});
	expect(reviewAction(press('0', { code: 'Digit0' }))).toBeNull();
});

test('nothing happens while typing or with a modifier', () => {
	expect(reviewAction(press('a', { editable: true }))).toBeNull();
	expect(reviewAction(press('1', { code: 'Digit1', editable: true }))).toBeNull();
	expect(reviewAction(press('a', { ctrlKey: true }))).toBeNull();
	expect(reviewAction(press('r', { metaKey: true }))).toBeNull();
	expect(reviewAction(press('j', { altKey: true }))).toBeNull();
	expect(reviewAction(press('x'))).toBeNull();
});

test('the editor keys', () => {
	expect(editorAction(press('j'))).toEqual({ type: 'next' });
	expect(editorAction(press('ArrowLeft'))).toEqual({ type: 'previous' });
	expect(editorAction(press('b'))).toEqual({ type: 'flip' });
	expect(editorAction(press('r'))).toEqual({ type: 'rotate', by: 90 });
	expect(editorAction(press('R', { shiftKey: true }))).toEqual({ type: 'rotate', by: -90 });
	expect(editorAction(press('c'))).toEqual({ type: 'crop' });
	expect(editorAction(press('Escape'))).toEqual({ type: 'leave' });
	expect(editorAction(press('?', { shiftKey: true }))).toEqual({ type: 'help' });
	expect(editorAction(press('4', { code: 'Digit4' }))).toEqual({ type: 'accept', n: 4 });
	expect(editorAction(press('$', { code: 'Digit4', shiftKey: true }))).toBeNull();
	for (const key of ['a', 'i', 'e', 'x', 'ArrowUp', 'ArrowDown']) {
		expect(editorAction(press(key))).toBeNull();
	}
	expect(editorAction(press('r', { editable: true }))).toBeNull();
	expect(editorAction(press('j', { ctrlKey: true }))).toBeNull();
});

test('a key both screens have means the same on both', () => {
	for (const key of ['j', 'k', 'ArrowLeft', 'ArrowRight', 'Escape', '?']) {
		expect(editorAction(press(key))).toEqual(reviewAction(press(key)));
	}
	expect(editorAction(press('1', { code: 'Digit1' }))).toEqual(
		reviewAction(press('1', { code: 'Digit1' }))
	);
	// the editor's own keys are free in the review
	for (const key of ['b', 'r', 'c']) expect(reviewAction(press(key))).toBeNull();
});

test('the keys the editor of M9 reserves are not used by the review', () => {
	for (const key of ['b', 'r', 'R', 'c']) {
		expect(reviewAction(press(key, { shiftKey: key === 'R' }))).toBeNull();
	}
	const review = keysOf('review').map((key) => key.id);
	expect(review).not.toContain('flip');
	expect(review).not.toContain('rotate');
	expect(review).not.toContain('crop');
	expect(keysOf('editor').map((key) => key.id)).toEqual(
		expect.arrayContaining([
			'next',
			'previous',
			'leave',
			'help',
			'accept',
			'flip',
			'rotate',
			'crop'
		])
	);
});

test('the date offer key is the editor’s alone', () => {
	expect(keysOf('editor').map((key) => key.id)).toContain('date_offer');
	expect(keysOf('review').map((key) => key.id)).not.toContain('date_offer');
});

test('every key is listed once, with its alternatives and a text', () => {
	expect(new Set(KEYS.map((key) => key.id)).size).toBe(KEYS.length);
	const shown = KEYS.flatMap((key) => key.keys.map((shortcut) => `${key.id}:${shortcut}`));
	expect(new Set(shown).size).toBe(shown.length);
	for (const key of KEYS) {
		expect(key.keys.length).toBeGreaterThan(0);
		expect(key.label()).not.toBe('');
	}
});

test('the check page lists its keys in the shared help', () => {
	expect(keysOf('check').map((k) => k.id)).toEqual(
		expect.arrayContaining([
			'check_move',
			'check_select',
			'check_swap',
			'check_no_back',
			'check_attach',
			'check_shift',
			'check_discard',
			'check_looks_right',
			'help'
		])
	);
	expect(keysOf('review').map((k) => k.id)).not.toContain('check_swap');
});

// a stand-in for an element: its role, and whether it sits inside an open menu, list or dialog
const element = (tagName: string, role: string | null = null, inside = false) =>
	({
		tagName,
		isContentEditable: false,
		getAttribute: () => role,
		closest: () => (inside ? {} : null)
	}) as unknown as EventTarget;

test('keys from fields, menus, lists and dialogs are not for the page', () => {
	expect(isEditable(null)).toBe(false);
	expect(isEditable(element('BODY'))).toBe(false);
	expect(isEditable(element('BUTTON'))).toBe(false);
	expect(isEditable(element('INPUT'))).toBe(true);
	expect(isEditable(element('DIV', 'textbox'))).toBe(true);
	expect(isEditable(element('DIV', 'menuitem', true))).toBe(true);
	expect(isEditable(element('LI', 'option', true))).toBe(true);
	expect(isEditable(element('BUTTON', null, true))).toBe(true);
});
