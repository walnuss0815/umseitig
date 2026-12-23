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

// Both coordinates as typed, for a place that needs them; null when one is blank or not in range.
export function requiredCoordinates(
	latitude: string,
	longitude: string
): { latitude: number; longitude: number } | null {
	const lat = parseCoordinate(latitude);
	const lon = parseCoordinate(longitude);
	if (lat === null || lon === null || placeProblem(latitude, longitude) !== null) return null;
	return { latitude: lat, longitude: lon };
}

const part = (letters: string) =>
	`(?:([${letters}])\\s*)?([+-]?\\d{1,3}(?:[.,]\\d+)?)\\s*°?(?:\\s*([${letters}]))?`;
const PAIR = new RegExp(`^${part('NS')}(\\s*;\\s*|\\s*,\\s+|\\s+|,)${part('EOW')}$`, 'i');
const MAX_PAIR_LENGTH = 80;

// "51.1079, 17.0385", "51,1079; 17,0385", "(51.1 17.0)", "33.9° S 18.4° O", "N 51.1, E 17.0" as
// degrees; anything else, or out of range, is null.
// shortcut: degrees-minutes-seconds are not read, add them when people paste them
export function parsePair(text: string): { latitude: number; longitude: number } | null {
	if (text.length > MAX_PAIR_LENGTH) return null;
	const match = PAIR.exec(
		text
			.replace(/\s+/g, ' ')
			.trim()
			.replace(/^\((.*)\)$/, '$1')
			.trim()
			.replace(/º/g, '°')
			.replace(/\u2212/g, '-')
	);
	if (!match) return null;
	const [, latBefore, first, latAfter, separator, lonBefore, second, lonAfter] = match;
	// a bare comma is a separator only when it cannot be a decimal comma
	if (separator === ',' && !(first.includes('.') && second.includes('.'))) return null;
	const degrees = (value: string, before?: string, after?: string, negative = '') => {
		const letter = before ?? after;
		// one hemisphere letter, at one end, and no minus sign next to it
		if ((before && after) || (letter && value.startsWith('-'))) return NaN;
		const number = Number(value.replace(',', '.'));
		return letter && negative.includes(letter.toUpperCase()) ? -number : number;
	};
	const latitude = degrees(first, latBefore, latAfter, 'S');
	const longitude = degrees(second, lonBefore, lonAfter, 'W');
	return Math.abs(latitude) <= 90 && Math.abs(longitude) <= 180 ? { latitude, longitude } : null;
}
