import type { AlbumDetail, Candidate, PhotoOut, SuggestionOut } from '#lib/api/client.js';
import { periodText } from '#lib/albums/form.js';
import { m } from '#lib/paraglide/messages.js';
import { getLocale } from '#lib/paraglide/runtime.js';
import { formatDate } from '#lib/photos/dates.js';
import { numberOf, type Sides } from '#lib/suggestions/numbers.js';
import { placeKey } from '#lib/places/key.js';

// What a suggestion's `value` holds, by field. Everything in it that a model read is data from a
// photo: it is shown as text by Svelte (escaped) and never as markup.
type Value = Record<string, unknown>;
const asText = (value: unknown): string =>
	typeof value === 'string' ? value : typeof value === 'number' ? String(value) : '';

const valueOf = (s: Pick<SuggestionOut, 'value'>): Value =>
	s.value !== null && typeof s.value === 'object' ? (s.value as Value) : {};

const LABELS: Record<string, () => string> = {
	date: () => m.photopage_field_date(),
	place: () => m.photopage_field_place(),
	back_text: () => m.photopage_field_back_text(),
	names: () => m.photopage_field_back_names(),
	caption: () => m.photopage_field_caption(),
	rotation: () => m.review_field_rotation(),
	period: () => m.review_field_period(),
	notes: () => m.review_field_notes()
};

export const fieldLabel = (field: string) => (LABELS[field] ?? (() => field))();

// The order a suggestion list is shown in: by the fixed number of the type (the keys 1–9), those
// without a number last.
export function sortSuggestions(list: SuggestionOut[], sides: Sides): SuggestionOut[] {
	const rank = (s: SuggestionOut) => numberOf(s, sides) ?? 99;
	return [...list].sort(
		(a, b) =>
			rank(a) - rank(b) || a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id)
	);
}

const coordinates = (lat: unknown, lon: unknown) =>
	typeof lat === 'number' && typeof lon === 'number' ? `${lat}, ${lon}` : null;

const placeText = (name: unknown, lat: unknown, lon: unknown) =>
	[typeof name === 'string' ? name.trim() : '', coordinates(lat, lon)].filter(Boolean).join(' · ');

export function valueText(s: Pick<SuggestionOut, 'field' | 'value'>): string {
	const v = valueOf(s);
	switch (s.field) {
		case 'date':
			return typeof v.value === 'string'
				? formatDate(
						v.value,
						typeof v.precision === 'string' ? v.precision : 'day',
						v.approximate === true
					)
				: asText(v.text);
		case 'place':
			return placeText(v.name, v.latitude, v.longitude);
		case 'rotation':
			return m.review_rotation_value({ degrees: Number(v.rotation ?? 0) });
		case 'period':
			return typeof v.start === 'string' && typeof v.end === 'string'
				? `${asText(v.text)} (${periodText(v.start, v.end)})`
				: asText(v.text);
		default:
			return typeof s.value === 'string' ? s.value : '';
	}
}

// The text the model read before it was turned into the value, when that is not the value itself.
export function originalText(s: Pick<SuggestionOut, 'field' | 'value' | 'origin'>): string | null {
	if (s.origin === 'album_period') return null;
	const text = valueOf(s).text;
	if (typeof text !== 'string' || !text.trim()) return null;
	return text.trim() === valueText(s) ? null : text.trim();
}

// Both readers read the same date.
export const agrees = (s: Pick<SuggestionOut, 'value'>) => valueOf(s).agreement === true;

export function sourceText(
	s: Pick<SuggestionOut, 'origin' | 'sources' | 'album_id' | 'value' | 'ai_match'>
): string {
	if (s.origin === 'album_period') return m.review_source_period();
	if (s.ai_match) return m.review_source_ai();
	if (s.origin === 'lookup') {
		return valueOf(s).source === 'custom' ? m.review_source_places() : m.review_source_lookup();
	}
	if (s.sources.length === 0) return m.review_source_none();
	return s.sources
		.map((source) =>
			source.reader_slot === null
				? m.review_source_orientation()
				: m.review_source_reader({
						reader: source.reader_slot === 'reader_2' ? 2 : 1,
						model: source.model
					})
		)
		.map((text) => (s.album_id ? m.review_source_envelope({ source: text }) : text))
		.join(', ');
}

export function candidatesOf(s: Pick<SuggestionOut, 'candidates'>): Candidate[] {
	return (s.candidates ?? []) as unknown as Candidate[];
}

// "Wrocław, Lower Silesia, PL (Breslau) · 640,000 inhabitants": the name the text used follows the
// place, or comes first ("Breslau — Wrocław, …") when only its start was typed. A custom place has
// no country and no size.
export function candidateText(c: Candidate, locale = getLocale()): string {
	const place = [c.name, c.admin1, c.country].filter(Boolean).join(', ');
	const other = Boolean(c.matched_name) && c.matched_name !== c.name;
	const lead = other && c.match === 'prefix';
	const text = lead
		? `${c.matched_name} — ${place}`
		: other
			? `${place} (${c.matched_name})`
			: place;
	if (c.source === 'custom') return text;
	const people = new Intl.NumberFormat(locale).format(c.population);
	return `${text} · ${m.review_population({ people })}`;
}

// The value of the field the suggestion is for, as text, or null while there is none.
export function currentText(
	s: Pick<SuggestionOut, 'field' | 'side_id'>,
	photo: PhotoOut | null,
	album: AlbumDetail | null
): string | null {
	if (photo) {
		switch (s.field) {
			case 'date':
				return photo.date_value
					? formatDate(photo.date_value, photo.date_precision, photo.date_approximate)
					: photo.date_text || null;
			case 'place':
				return placeText(photo.place_name, photo.latitude, photo.longitude) || null;
			case 'back_text':
				return photo.back_text || null;
			case 'names':
				return photo.back_names || null;
			case 'caption':
				return photo.caption || null;
			case 'rotation': {
				const side = [photo.front, photo.back].find((x) => x && x.id === s.side_id);
				return side && side.rotation !== 0 ? `${side.rotation}°` : null;
			}
		}
	}
	if (album) {
		switch (s.field) {
			case 'period':
				return album.period_text || null;
			case 'place':
				return placeText(album.place_name, album.latitude, album.longitude) || null;
			case 'notes':
				return album.notes || null;
		}
	}
	return null;
}

const sameName = (a: string, b: string) => placeKey(a) === placeKey(b);

// The saved name of a place suggestion that only adds coordinates to it (the exact lookup, or the
// model taking the name to mean a custom place): accepting keeps the name, so it overwrites nothing
// even when a person set the name. Null for any other suggestion, and while the coordinates still
// wait for a choice among candidates.
export function keptName(
	s: Pick<SuggestionOut, 'field' | 'value' | 'origin'>,
	photo: PhotoOut | null,
	album: AlbumDetail | null
): string | null {
	const target = photo ?? album;
	const v = valueOf(s);
	const saved = target?.place_name?.trim();
	return s.field === 'place' &&
		(s.origin === 'lookup' || s.origin === 'model') &&
		saved &&
		target?.latitude == null &&
		typeof v.latitude === 'number' &&
		typeof v.longitude === 'number' &&
		sameName(asText(v.name), saved)
		? saved
		: null;
}

export const rotationDelta = (current: number, suggested: number) =>
	(((suggested - current) % 360) + 360) % 360;

// What the edit field starts with: the text of a date (so it is read the same way again), the
// value of a text, the rotation.
export function editStart(s: SuggestionOut): string {
	const v = valueOf(s);
	switch (s.field) {
		case 'date':
		case 'period':
			return asText(v.text);
		case 'rotation':
			return asText(v.rotation || 0);
		case 'place':
			return asText(v.name);
		default:
			return typeof s.value === 'string' ? s.value : '';
	}
}

export type PlaceEdit = { name: string; latitude: string; longitude: string };

export function placeStart(s: Pick<SuggestionOut, 'value'>): PlaceEdit {
	const v = valueOf(s);
	return {
		name: asText(v.name),
		latitude: typeof v.latitude === 'number' ? String(v.latitude) : '',
		longitude: typeof v.longitude === 'number' ? String(v.longitude) : ''
	};
}

// What the API takes as the edited value of a suggestion; null while the edit holds nothing that
// can be saved.
export function editedValue(
	s: Pick<SuggestionOut, 'field'>,
	text: string,
	place: PlaceEdit
): unknown {
	if (s.field === 'place') {
		const latitude = place.latitude.trim() === '' ? null : Number(place.latitude.replace(',', '.'));
		const longitude =
			place.longitude.trim() === '' ? null : Number(place.longitude.replace(',', '.'));
		const name = place.name.trim() || null;
		if ((latitude === null) !== (longitude === null)) return null;
		if (Number.isNaN(latitude) || Number.isNaN(longitude)) return null;
		if (name === null && latitude === null) return null;
		return { name, latitude, longitude };
	}
	if (s.field === 'rotation') return Number(text);
	return text.trim() === '' ? null : text.trim();
}
