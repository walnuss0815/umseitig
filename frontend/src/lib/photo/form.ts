import type { PhotoOut, PhotoPatch } from '#lib/api/client.js';

export type PhotoForm = {
	own_description: string;
	back_text: string;
	back_names: string;
	caption: string;
	date_text: string;
	place_name: string;
	// kept as typed; see `coordinate`
	latitude: string;
	longitude: string;
	tags: string[];
	albums: string[];
};

// The place is written as a unit, so its three inputs are one field.
export type Field =
	| 'own_description'
	| 'back_text'
	| 'back_names'
	| 'caption'
	| 'date_text'
	| 'place'
	| 'tags'
	| 'albums';

export const FIELDS: Field[] = [
	'own_description',
	'back_text',
	'back_names',
	'caption',
	'date_text',
	'place',
	'tags',
	'albums'
];

export function fromPhoto(photo: PhotoOut): PhotoForm {
	return {
		own_description: photo.own_description ?? '',
		back_text: photo.back_text ?? '',
		back_names: photo.back_names ?? '',
		caption: photo.caption ?? '',
		date_text: photo.date_text ?? '',
		place_name: photo.place_name ?? '',
		latitude: photo.latitude === null ? '' : String(photo.latitude),
		longitude: photo.longitude === null ? '' : String(photo.longitude),
		tags: photo.tags.map((tag) => tag.name),
		albums: photo.albums.map((album) => album.id)
	};
}

// "" is no value, a comma is accepted as the decimal sign, anything else that is no number is NaN.
export function coordinate(text: string): number | null {
	const clean = text.trim().replace(',', '.');
	return clean === '' ? null : Number(clean);
}

export type PlaceProblem = 'both' | 'range' | null;

// The backend wants both coordinates or none, latitude within ±90 and longitude within ±180.
export function placeProblem(form: PhotoForm): PlaceProblem {
	const lat = coordinate(form.latitude);
	const lng = coordinate(form.longitude);
	if ((lat === null) !== (lng === null)) return 'both';
	if (lat !== null && lng !== null) {
		if (!(Math.abs(lat) <= 90) || !(Math.abs(lng) <= 180)) return 'range';
	}
	return null;
}

const key = (name: string) => name.trim().toLowerCase();

function sameSet(a: string[], b: string[], normalize: (s: string) => string) {
	const left = new Set(a.map(normalize));
	const right = new Set(b.map(normalize));
	return left.size === right.size && [...left].every((item) => right.has(item));
}

export function same(field: Field, a: PhotoForm, b: PhotoForm): boolean {
	switch (field) {
		case 'place':
			return (
				a.place_name.trim() === b.place_name.trim() &&
				coordinate(a.latitude) === coordinate(b.latitude) &&
				coordinate(a.longitude) === coordinate(b.longitude)
			);
		case 'tags':
			return sameSet(a.tags, b.tags, key);
		case 'albums':
			return sameSet(a.albums, b.albums, (id) => id);
		default:
			return a[field].trim() === b[field].trim();
	}
}

// The fields of `form` that differ from `base`, which is what the form was filled from.
export function changedFields(base: PhotoForm, form: PhotoForm): Field[] {
	return FIELDS.filter((field) => !same(field, base, form));
}

// The request body for the given fields; the backend writes only what is sent.
export function toPatch(form: PhotoForm, fields: Field[], version: number): PhotoPatch {
	const body: Record<string, unknown> = { version };
	for (const field of fields) {
		if (field === 'place') {
			body.place = {
				name: form.place_name.trim() || null,
				latitude: coordinate(form.latitude),
				longitude: coordinate(form.longitude)
			};
		} else if (field === 'tags') {
			body.tags = form.tags;
		} else if (field === 'albums') {
			body.albums = form.albums;
		} else {
			body[field] = form[field].trim() || null;
		}
	}
	return body as unknown as PhotoPatch;
}

const copyField = (field: Field, from: PhotoForm, to: PhotoForm) => {
	if (field === 'place') {
		to.place_name = from.place_name;
		to.latitude = from.latitude;
		to.longitude = from.longitude;
	} else if (field === 'tags') to.tags = [...from.tags];
	else if (field === 'albums') to.albums = [...from.albums];
	else to[field] = from[field];
};

// Real clashes: fields I changed that someone else changed too, to another value. A field only I
// changed, or one that now holds what I want, needs no decision.
export function conflicts(base: PhotoForm, mine: PhotoForm, current: PhotoForm): Field[] {
	return changedFields(base, mine).filter(
		(field) => !same(field, base, current) && !same(field, mine, current)
	);
}

// The form after the saved photo moved on: my changes stay, everything else follows `current`.
export function rebase(base: PhotoForm, mine: PhotoForm, current: PhotoForm): PhotoForm {
	const merged = { ...current, tags: [...current.tags], albums: [...current.albums] };
	for (const field of changedFields(base, mine)) copyField(field, mine, merged);
	return merged;
}
