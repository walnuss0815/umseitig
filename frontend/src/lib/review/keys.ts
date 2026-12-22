import { m } from '#lib/paraglide/messages.js';

// Every keyboard shortcut of the review screen, the photo editor and the import check, in one
// place: the key handling and the `?` help read this list, so a key means the same everywhere.
// `scopes` says where a key works; the review must not use an editor key for something else.

export type Scope = 'review' | 'editor' | 'check';

export type KeyDef = {
	id: string;
	// what is shown in the help, one entry per alternative
	keys: string[];
	label: () => string;
	scopes: Scope[];
};

export const KEYS: KeyDef[] = [
	{ id: 'accept_all', keys: ['A'], label: () => m.key_accept_all(), scopes: ['review'] },
	{ id: 'ignore_all', keys: ['I'], label: () => m.key_ignore_all(), scopes: ['review'] },
	{ id: 'accept', keys: ['1 – 9'], label: () => m.key_accept(), scopes: ['review', 'editor'] },
	{ id: 'date_offer', keys: ['1'], label: () => m.key_date_offer(), scopes: ['editor'] },
	{ id: 'ignore', keys: ['Shift + 1 – 9'], label: () => m.key_ignore(), scopes: ['review'] },
	{ id: 'edit', keys: ['E'], label: () => m.key_edit(), scopes: ['review'] },
	{ id: 'next', keys: ['J', '→'], label: () => m.key_next(), scopes: ['review', 'editor'] },
	{ id: 'previous', keys: ['K', '←'], label: () => m.key_previous(), scopes: ['review', 'editor'] },
	{ id: 'leave', keys: ['Esc'], label: () => m.key_leave(), scopes: ['review', 'editor'] },
	{ id: 'help', keys: ['?'], label: () => m.key_help(), scopes: ['review', 'editor', 'check'] },
	{ id: 'flip', keys: ['B'], label: () => m.key_flip(), scopes: ['editor'] },
	{ id: 'rotate', keys: ['R', 'Shift + R'], label: () => m.key_rotate(), scopes: ['editor'] },
	{ id: 'crop', keys: ['C'], label: () => m.key_crop(), scopes: ['editor'] },
	{
		id: 'check_move',
		keys: ['←', '→', 'J', 'K'],
		label: () => m.check_key_move(),
		scopes: ['check']
	},
	{ id: 'check_select', keys: ['X'], label: () => m.check_key_select(), scopes: ['check'] },
	{ id: 'check_swap', keys: ['S'], label: () => m.check_swap(), scopes: ['check'] },
	{ id: 'check_no_back', keys: ['N'], label: () => m.check_no_back(), scopes: ['check'] },
	{ id: 'check_attach', keys: ['A'], label: () => m.check_attach(), scopes: ['check'] },
	{ id: 'check_shift', keys: ['H'], label: () => m.check_shift(), scopes: ['check'] },
	{ id: 'check_discard', keys: ['D'], label: () => m.check_discard(), scopes: ['check'] },
	{ id: 'check_looks_right', keys: ['C'], label: () => m.check_looks_right(), scopes: ['check'] }
];

export const keysOf = (scope: Scope) => KEYS.filter((key) => key.scopes.includes(scope));

export type ReviewAction =
	| { type: 'accept_all' }
	| { type: 'ignore_all' }
	| { type: 'accept'; n: number }
	| { type: 'ignore'; n: number }
	| { type: 'edit' }
	| { type: 'next' }
	| { type: 'previous' }
	| { type: 'leave' }
	| { type: 'help' };

export type EditorAction =
	| { type: 'next' }
	| { type: 'previous' }
	| { type: 'leave' }
	| { type: 'help' }
	| { type: 'accept'; n: number }
	| { type: 'flip' }
	| { type: 'rotate'; by: 90 | -90 }
	| { type: 'crop' };

export type KeyInput = {
	key: string;
	code: string;
	shiftKey: boolean;
	ctrlKey: boolean;
	metaKey: boolean;
	altKey: boolean;
	// the key was pressed while typing into a field
	editable: boolean;
};

const LETTERS: Record<string, ReviewAction> = {
	a: { type: 'accept_all' },
	i: { type: 'ignore_all' },
	e: { type: 'edit' },
	j: { type: 'next' },
	k: { type: 'previous' }
};

const ARROWS: Record<string, ReviewAction> = {
	ArrowRight: { type: 'next' },
	ArrowLeft: { type: 'previous' },
	Escape: { type: 'leave' }
};

export function reviewAction(input: KeyInput): ReviewAction | null {
	if (input.editable || input.ctrlKey || input.metaKey || input.altKey) return null;
	// the digit row and the number pad; `code` because Shift changes what `key` says
	const digit = /^(?:Digit|Numpad)([1-9])$/.exec(input.code);
	if (digit) return { type: input.shiftKey ? 'ignore' : 'accept', n: Number(digit[1]) };
	if (input.key === '?') return { type: 'help' };
	return ARROWS[input.key] ?? LETTERS[input.key.toLowerCase()] ?? null;
}

const EDITOR_LETTERS: Record<string, EditorAction> = {
	j: { type: 'next' },
	k: { type: 'previous' },
	b: { type: 'flip' },
	c: { type: 'crop' }
};

// The same keys as the review where both have the action; `b`, `r` and `c` are the editor's own.
// There is no ignore key in the editor: Shift with a digit does nothing.
export function editorAction(input: KeyInput): EditorAction | null {
	if (input.editable || input.ctrlKey || input.metaKey || input.altKey) return null;
	const digit = /^(?:Digit|Numpad)([1-9])$/.exec(input.code);
	if (digit) return input.shiftKey ? null : { type: 'accept', n: Number(digit[1]) };
	if (input.key === '?') return { type: 'help' };
	if (input.key === 'ArrowRight') return { type: 'next' };
	if (input.key === 'ArrowLeft') return { type: 'previous' };
	if (input.key === 'Escape') return { type: 'leave' };
	const letter = input.key.toLowerCase();
	if (letter === 'r') return { type: 'rotate', by: input.shiftKey ? -90 : 90 };
	return EDITOR_LETTERS[letter] ?? null;
}

export const keyInput = (event: KeyboardEvent): KeyInput => ({
	key: event.key,
	code: event.code,
	shiftKey: event.shiftKey,
	ctrlKey: event.ctrlKey,
	metaKey: event.metaKey,
	altKey: event.altKey,
	editable: isEditable(event.target)
});

// Whether a key event is not for the page: it comes from something the person types into, or from
// an open menu, list or dialog, which have their own keys.
export function isEditable(target: EventTarget | null): boolean {
	const element = target as HTMLElement | null;
	if (typeof element?.closest !== 'function') return false;
	return (
		element.isContentEditable ||
		['INPUT', 'TEXTAREA', 'SELECT'].includes(element.tagName) ||
		element.getAttribute('role') === 'textbox' ||
		element.getAttribute('role') === 'radio' ||
		element.closest('[role=menu], [role=listbox], [role=dialog]') !== null
	);
}
