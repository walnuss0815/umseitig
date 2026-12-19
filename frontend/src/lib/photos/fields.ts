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
