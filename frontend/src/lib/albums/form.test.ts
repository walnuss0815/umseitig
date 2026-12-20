import { expect, test } from 'vitest';
import type { AlbumDetail } from '#lib/api/client.js';
import { changes, countsText, differences, formOf, periodText } from './form.js';

const album = (extra: Partial<AlbumDetail> = {}): AlbumDetail => ({
	id: 'a1',
	name: 'Summer 1987',
	period_text: null,
	period_start: null,
	period_end: null,
	cover: null,
	photo_count: 3,
	dated_count: 1,
	reviewed_count: 0,
	description: null,
	notes: null,
	place_name: null,
	latitude: null,
	longitude: null,
	envelope_side_id: 'env',
	cover_side_id: null,
	version: 4,
	...extra
});

test('an untouched form changes nothing', () => {
	const a = album({ description: 'At the lake', latitude: 47.5, longitude: 9.1 });
	expect(changes(formOf(a), a)).toEqual({});
});

test('only edited fields are sent, blank ones clear the value', () => {
	const a = album({ description: 'At the lake', notes: 'old' });
	const form = {
		...formOf(a),
		name: '  Lake trip ',
		description: '  ',
		period_text: 'Summer 1987'
	};
	expect(changes(form, a)).toEqual({
		name: 'Lake trip',
		description: null,
		period_text: 'Summer 1987'
	});
});

test('the coordinates travel together and accept a decimal comma', () => {
	const form = { ...formOf(album()), latitude: '47,5', longitude: '9.1' };
	expect(changes(form, album())).toEqual({ latitude: 47.5, longitude: 9.1 });
	const a = album({ latitude: 47.5, longitude: 9.1 });
	expect(changes({ ...formOf(a), latitude: '', longitude: '' }, a)).toEqual({
		latitude: null,
		longitude: null
	});
});

test('a conflict lists only what someone else changed to something else than wished', () => {
	const was = album();
	const current = album({ name: 'Lake trip', notes: 'same', cover_side_id: 'env' });
	const rows = differences(
		{ name: 'Holiday', notes: 'same', cover_side_id: null, place_name: 'Konstanz' },
		current,
		was
	);
	// the place was not touched by anyone else, so it is no conflict; notes became what we want
	expect(rows).toEqual([
		{ key: 'name', mine: 'Holiday', theirs: 'Lake trip' },
		{ key: 'cover', mine: 'auto', theirs: 'envelope' }
	]);
});

test('a field only we edited is no conflict when the version moved for another field', () => {
	const was = album({ description: 'old' });
	const current = album({ description: 'old', notes: 'theirs' });
	expect(differences({ description: 'mine' }, current, was)).toEqual([]);
	expect(differences({ cover_side_id: 'env' }, current, was)).toEqual([]);
	expect(differences({ latitude: 1, longitude: 2 }, current, was)).toEqual([]);
});

test('a place changed by someone else is a conflict', () => {
	const was = album({ place_name: 'Lake' });
	const current = album({ place_name: 'Sea', latitude: 1, longitude: 2 });
	expect(differences({ place_name: 'Mountain' }, current, was)).toEqual([
		{ key: 'place', mine: 'Mountain · 1, 2', theirs: 'Sea · 1, 2' }
	]);
});

test('a wish the album already has is no conflict', () => {
	const was = album();
	expect(differences({ name: 'Summer 1987' }, album(), was)).toEqual([]);
	expect(differences({ name: 'X' }, album({ name: 'X' }), was)).toEqual([]);
});

test('a period reads as start to end, one day alone', () => {
	expect(periodText('1987-06-01', '1987-08-31', 'en')).toBe('June 1, 1987 – August 31, 1987');
	expect(periodText('1987-06-01', '1987-06-01', 'en')).toBe('June 1, 1987');
	expect(periodText(null, null, 'en')).toBe('');
});

test('the counts say one photo in the singular', () => {
	expect(countsText(12, 7, 3)).toBe('12 photos · 7 dated · 3 reviewed');
	expect(countsText(1, 0, 0)).toBe('1 photo · 0 dated · 0 reviewed');
});
