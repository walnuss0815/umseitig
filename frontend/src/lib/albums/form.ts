import type { AlbumDetail, AlbumPatch } from '#lib/api/client.js';
import { m } from '#lib/paraglide/messages.js';
import { getLocale } from '#lib/paraglide/runtime.js';
import { parseCoordinate } from '#lib/photos/fields.js';

// The album fields as the edit form holds them: text, so nothing is lost while typing.
export type AlbumForm = {
	name: string;
	description: string;
	period_text: string;
	place_name: string;
	latitude: string;
	longitude: string;
	notes: string;
};

export type Patch = Omit<AlbumPatch, 'version'>;

export const formOf = (album: AlbumDetail): AlbumForm => ({
	name: album.name,
	description: album.description ?? '',
	period_text: album.period_text ?? '',
	place_name: album.place_name ?? '',
	latitude: album.latitude?.toString() ?? '',
	longitude: album.longitude?.toString() ?? '',
	notes: album.notes ?? ''
});

const blankToNull = (text: string) => text.trim() || null;

// What the form changed against the album it was made from; a blank field clears the value. The
// coordinates travel together.
export function changes(form: AlbumForm, album: AlbumDetail): Patch {
	const was = formOf(album);
	const patch: Patch = {};
	if (form.name !== was.name) patch.name = form.name.trim();
	for (const key of ['description', 'period_text', 'place_name', 'notes'] as const) {
		if (form[key] !== was[key]) patch[key] = blankToNull(form[key]);
	}
	if (form.latitude !== was.latitude || form.longitude !== was.longitude) {
		patch.latitude = parseCoordinate(form.latitude);
		patch.longitude = parseCoordinate(form.longitude);
	}
	return patch;
}

// 'auto' (no cover chosen), 'envelope' or 'photo': what a cover choice stands for.
export type CoverKind = 'auto' | 'envelope' | 'photo';

export const coverKind = (side: string | null, album: AlbumDetail): CoverKind =>
	side === null ? 'auto' : side === album.envelope_side_id ? 'envelope' : 'photo';

export type Difference = {
	key: 'name' | 'description' | 'period_text' | 'place' | 'notes' | 'cover';
	// the value the user wanted and the one in the album now; a cover is a CoverKind (or a side id)
	mine: string;
	theirs: string;
};

const place = (name: string | null | undefined, lat: number | null, lon: number | null) =>
	[name, lat !== null && lon !== null ? `${lat}, ${lon}` : null].filter(Boolean).join(' · ');

// What the user has to decide on after a version conflict: the wanted changes of a field that
// someone else changed since `was` (the album the edit started from) to something else than what
// is wanted. A field nobody touched is no conflict, even though the version moved.
export function differences(patch: Patch, current: AlbumDetail, was: AlbumDetail): Difference[] {
	const rows: Difference[] = [];
	for (const key of ['name', 'description', 'period_text', 'notes'] as const) {
		const mine = patch[key] ?? '';
		const theirs = current[key] ?? '';
		if (key in patch && theirs !== (was[key] ?? '') && mine !== theirs) {
			rows.push({ key, mine, theirs });
		}
	}
	if ('place_name' in patch || 'latitude' in patch) {
		const mine = place(
			'place_name' in patch ? patch.place_name : current.place_name,
			'latitude' in patch ? (patch.latitude ?? null) : current.latitude,
			'longitude' in patch ? (patch.longitude ?? null) : current.longitude
		);
		const theirs = place(current.place_name, current.latitude, current.longitude);
		if (theirs !== place(was.place_name, was.latitude, was.longitude) && mine !== theirs) {
			rows.push({ key: 'place', mine, theirs });
		}
	}
	if ('cover_side_id' in patch) {
		const mine = patch.cover_side_id ?? null;
		if (current.cover_side_id !== was.cover_side_id && mine !== current.cover_side_id) {
			rows.push({
				key: 'cover',
				mine: coverKind(mine, current),
				theirs: coverKind(current.cover_side_id, current)
			});
		}
	}
	return rows;
}

// "1987-06-01" (a calendar day) in the reader's language.
export function formatDay(day: string, locale = getLocale()): string {
	const [year, month, date] = day.split('-').map(Number);
	return new Intl.DateTimeFormat(locale, { dateStyle: 'long' }).format(
		new Date(year, month - 1, date)
	);
}

// "1 June 1987 – 31 August 1987", one day when start and end are the same.
export function periodText(start: string | null, end: string | null, locale = getLocale()): string {
	if (!start) return '';
	const first = formatDay(start, locale);
	return !end || end === start ? first : `${first} – ${formatDay(end, locale)}`;
}

// "12 photos · 7 dated · 3 reviewed"
export const countsText = (photos: number, dated: number, reviewed: number) =>
	photos === 1
		? m.album_counts_one({ dated, reviewed })
		: m.album_counts({ photos, dated, reviewed });
