import { errorText } from '#lib/errors.js';
import { m } from '#lib/paraglide/messages.js';

export const DEFAULT_PATTERN = '{date}_{number}.jpg';
const PLACEHOLDER = /\{([^{}]*)\}/g;
const PLACEHOLDERS = ['date', 'number', 'album'];
// what the backend replaces in a name (control characters, what Windows refuses) or rejects
// eslint-disable-next-line no-control-regex -- the control characters are what is looked for
const ODD = /[/\\\x00-\x1f\x7f-\x9f:*?"<>|]/;
export const MAX_PATTERN = 100;

export type PatternProblem = 'placeholders' | 'number' | 'extension' | 'characters' | 'length';

// Mirrors `check_pattern` of the backend (export/names.py), so that the form tells at once.
export function patternProblem(pattern: string): PatternProblem | null {
	const names = [...pattern.matchAll(PLACEHOLDER)].map((found) => found[1]);
	if (pattern.length > MAX_PATTERN) return 'length';
	if (!names.every((name) => PLACEHOLDERS.includes(name))) return 'placeholders';
	if (names.filter((name) => name === 'number').length !== 1) return 'number';
	if (!pattern.toLowerCase().endsWith('.jpg') || /[/\\]/.test(pattern)) return 'extension';
	if (ODD.test(pattern) || pattern.includes('..') || /^[ .]|[ .]$/.test(pattern)) {
		return 'characters';
	}
	return null;
}

// The messages name the placeholders, and braces are the message format's own: they are handed in.
export const LITERALS = { date: '{date}', number: '{number}', album: '{album}' };

export const PATTERN_PROBLEMS: Record<PatternProblem, () => string> = {
	placeholders: () => m.targets_pattern_placeholders(LITERALS),
	number: () => m.targets_pattern_number(LITERALS),
	extension: m.targets_pattern_extension,
	characters: m.targets_pattern_characters,
	length: m.targets_pattern_length
};

// The file name a pattern gives the first photo of an album, for the form.
export function patternExample(pattern: string, album: string): string {
	const values: Record<string, string> = { date: '1974-06-01', number: '001', album };
	return pattern.replace(PLACEHOLDER, (found, name: string) => values[name] ?? found);
}

// shortcut: typed by hand until the API schema has `POST /targets/{id}/check` (Immich task);
// replace it with `api.POST('/targets/{target_id}/check', …)` after the merge.
export type TargetCheck = {
	ok: boolean;
	version?: string | null;
	missing_permissions: string[];
	error?: string | null;
};

export async function checkTarget(id: string): Promise<TargetCheck | string> {
	try {
		const response = await fetch(`/api/v1/targets/${id}/check`, {
			method: 'POST',
			credentials: 'same-origin',
			headers: { 'X-Umseitig': '1' }
		});
		if (response.ok) return (await response.json()) as TargetCheck;
		return errorText(await response.json().catch(() => undefined), response);
	} catch {
		return m.error_unknown();
	}
}
