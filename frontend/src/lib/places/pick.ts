import type { Candidate } from '#lib/api/client.js';

export type Picked = {
	name: string;
	latitude: string;
	longitude: string;
	alias: { placeId: string; placeName: string; typed: string } | null;
};

// The typed name stays; a match only adds coordinates. Picking after typing only the start of a
// name takes the name that matched. A custom place that matched by other words offers the typed
// name as an alias.
export function pick(typed: string, c: Candidate): Picked {
	const text = typed.trim();
	const name = c.match === 'prefix' || !text ? c.matched_name : text;
	const alias =
		c.source === 'custom' && (c.match === 'words' || c.match === 'similar')
			? { placeId: String(c.place_id), placeName: c.name, typed: name }
			: null;
	return { name, latitude: String(c.latitude), longitude: String(c.longitude), alias };
}
