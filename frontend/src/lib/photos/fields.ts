export type BulkKind = 'date' | 'place' | 'tags_add' | 'tags_remove' | 'album_add' | 'album_remove';

// The names plus the typed one (if any, and not in the list yet; tag names ignore case).
export function addName(names: string[], typed: string): string[] {
	const name = typed.trim();
	if (!name || names.some((n) => n.toLowerCase() === name.toLowerCase())) return names;
	return [...names, name];
}

// "48,2" and "48.2" are both a degree value; nothing readable gives null.
export function parseCoordinate(text: string): number | null {
	const value = text.trim().replace(',', '.');
	if (value === '') return null;
	const number = Number(value);
	return Number.isFinite(number) ? number : null;
}

// What keeps the coordinates from being saved: only one of the two, or not a degree value.
export function placeProblem(latitude: string, longitude: string): 'pair' | 'range' | null {
	const given = [latitude, longitude].map((text) => text.trim() !== '');
	if (given[0] !== given[1]) return 'pair';
	if (!given[0]) return null;
	const lat = parseCoordinate(latitude);
	const lon = parseCoordinate(longitude);
	return lat === null || lon === null || Math.abs(lat) > 90 || Math.abs(lon) > 180 ? 'range' : null;
}

const NUMBER = String.raw`(-?\d{1,3}(?:[.,]\d+)?)`;
const PAIR = new RegExp(
	`^${NUMBER}\\s*°?(?:\\s*([NS]))?(\\s*;\\s*|\\s*,\\s+|\\s+|,)${NUMBER}\\s*°?(?:\\s*([EOW]))?$`,
	'i'
);

// "51.1079, 17.0385", "51,1079; 17,0385", "(51.1 17.0)", "33.9° S 18.4° O" as degrees; anything
// else, or out of range, is null.
// shortcut: degrees-minutes-seconds are not read, add them when people paste them
export function parsePair(text: string): { latitude: number; longitude: number } | null {
	const match = PAIR.exec(
		text
			.trim()
			.replace(/^\((.*)\)$/, '$1')
			.trim()
	);
	if (!match) return null;
	const [, first, south, separator, second, west] = match;
	// a bare comma is a separator only when it cannot be a decimal comma
	if (separator === ',' && !(first.includes('.') && second.includes('.'))) return null;
	const sign = (value: string, negative: string | undefined, letters: string) =>
		negative && letters.includes(negative.toUpperCase())
			? -Math.abs(Number(value.replace(',', '.')))
			: Number(value.replace(',', '.'));
	const latitude = sign(first, south, 'S');
	const longitude = sign(second, west, 'W');
	return Math.abs(latitude) <= 90 && Math.abs(longitude) <= 180 ? { latitude, longitude } : null;
}
