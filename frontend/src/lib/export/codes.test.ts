import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test } from 'vitest';

const EXPORT = join(import.meta.dirname, '../../../../backend/src/umseitig/export');
const WORD = '"([a-z][a-z_]*)"';
// every way the export code of the backend names a code that reaches the user: the refusals of
// a request, the reasons of a failed item or a waiting run, and the result of a connection test
const SOURCES = [
	new RegExp(
		`\\b(?:TargetError|TargetUnreachable|ExportError|refuse|HTTPException)\\((?:\\d+,\\s*)?${WORD}`,
		'g'
	),
	new RegExp(`\\berror=${WORD}`, 'g'),
	new RegExp(`\\b(?:_wait\\(db, run|_fail\\(db, item),\\s*${WORD}`, 'g'),
	new RegExp(`errno\\.\\w+:\\s*${WORD}`, 'g'),
	new RegExp(`ERROR_CODES\\.get\\([^,()]+,\\s*${WORD}\\)`, 'g'),
	new RegExp(`\\bcode = ${WORD}(?: if .* else ${WORD})?`, 'g'),
	// a code with a status or reason appended (`immich_http_{status}`) is read without it
	new RegExp(`TargetError\\(f"([a-z_]+?)_\\{`, 'g'),
	new RegExp(`\\b(?:return\\s+${WORD}$|or\\s+${WORD}\\))`, 'gm'),
	new RegExp(`failed\\.append\\(\\(.*?,\\s*${WORD}\\)`, 'g')
];

function sources(dir: string): string[] {
	return readdirSync(dir, { withFileTypes: true }).flatMap((entry) =>
		entry.isDirectory()
			? sources(join(dir, entry.name))
			: entry.name.endsWith('.py')
				? [readFileSync(join(dir, entry.name), 'utf8')]
				: []
	);
}

function backendCodes(): string[] {
	const found = new Set<string>();
	for (const text of sources(EXPORT)) {
		for (const pattern of SOURCES) {
			for (const match of text.matchAll(pattern)) {
				for (const code of match.slice(1)) if (code) found.add(code);
			}
		}
	}
	return [...found].sort();
}

function messages(language: string): Record<string, string> {
	return JSON.parse(
		readFileSync(join(import.meta.dirname, `../../../messages/${language}.json`), 'utf8')
	) as Record<string, string>;
}

test('the scan finds the export codes', () => {
	const codes = backendCodes();
	expect(codes.length).toBeGreaterThan(40);
	expect(codes).toEqual(
		expect.arrayContaining([
			'immich_unreachable',
			'immich_key_rejected',
			'disk_full',
			'unexpected_error',
			'target_key_unreadable'
		])
	);
});

test.each(['de', 'en'])('every export code has a text in %s', (language) => {
	const texts = messages(language);
	const missing = backendCodes().filter((code) => !texts[`error_${code}`]);
	expect(missing).toEqual([]);
});
