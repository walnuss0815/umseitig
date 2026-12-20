import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test } from 'vitest';

const SRC = join(import.meta.dirname, '../../../../backend/src/umseitig');
// the routes of the readers, the suggestions and the places answer with `refuse(status, "code")`
// or an HTTPException with a code as its detail
const REFUSAL = /\b(?:refuse|HTTPException)\((?:status_code=)?\d+,\s*(?:detail=)?"([a-z][a-z_]*)"/g;

function files(dir: string): string[] {
	return readdirSync(dir, { withFileTypes: true }).flatMap((entry) =>
		entry.isDirectory()
			? files(join(dir, entry.name))
			: entry.name.endsWith('.py')
				? [join(dir, entry.name)]
				: []
	);
}

function backendCodes(): string[] {
	const found = new Set<string>();
	for (const dir of ['ai', 'places']) {
		for (const file of files(join(SRC, dir))) {
			for (const match of readFileSync(file, 'utf8').matchAll(REFUSAL)) found.add(match[1]);
		}
	}
	return [...found].sort();
}

function messages(language: string): Record<string, string> {
	return JSON.parse(
		readFileSync(join(import.meta.dirname, `../../../messages/${language}.json`), 'utf8')
	) as Record<string, string>;
}

test('the scan finds the codes of the AI, suggestion and places routes', () => {
	expect(backendCodes()).toEqual(
		expect.arrayContaining([
			'model_not_offered',
			'external_confirmation_required',
			'vision_check_required',
			'server_unreachable',
			'invalid_url',
			'not_open',
			'version_conflict',
			'no_period',
			'invalid_rotation',
			'not_a_candidate',
			'empty_value',
			'one_target_required'
		])
	);
});

test.each(['de', 'en'])('every AI code has a text in %s', (language) => {
	const texts = messages(language);
	expect(backendCodes().filter((code) => !texts[`error_${code}`])).toEqual([]);
});
