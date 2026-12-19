import { describe, expect, it } from 'vitest';
import type { PhotoOut } from '#lib/api/client.js';
import {
	changedFields,
	conflicts,
	fromPhoto,
	placeProblem,
	rebase,
	same,
	toPatch,
	type PhotoForm
} from './form.js';

const photo = (patch: Partial<PhotoOut> = {}): PhotoOut => ({
	id: '1',
	version: 3,
	own_description: null,
	back_text: 'Garmisch',
	back_names: null,
	caption: null,
	date_value: null,
	date_precision: null,
	date_approximate: false,
	date_text: null,
	place_name: null,
	latitude: null,
	longitude: null,
	origin_album_id: null,
	front: null,
	back: null,
	albums: [{ id: 'a1', name: 'Summer' }],
	tags: [
		{ id: 't1', name: 'Family' },
		{ id: 't2', name: 'Lake' }
	],
	deleted_at: null,
	...patch
});

const form = (patch: Partial<PhotoForm> = {}): PhotoForm => ({ ...fromPhoto(photo()), ...patch });

describe('fromPhoto', () => {
	it('turns nothing into empty text', () => {
		const result = fromPhoto(photo());
		expect(result.own_description).toBe('');
		expect(result.back_text).toBe('Garmisch');
		expect(result.latitude).toBe('');
		expect(result.tags).toEqual(['Family', 'Lake']);
		expect(result.albums).toEqual(['a1']);
	});
});

describe('changedFields', () => {
	it('is empty for an untouched form, also if only white space differs', () => {
		expect(changedFields(form(), form())).toEqual([]);
		expect(changedFields(form(), form({ back_text: ' Garmisch\n' }))).toEqual([]);
	});

	it('lists text fields that changed', () => {
		expect(changedFields(form(), form({ caption: 'Lake', date_text: 'Sommer 74' }))).toEqual([
			'caption',
			'date_text'
		]);
	});

	it('treats the place as one field', () => {
		const base = form();
		expect(changedFields(base, form({ place_name: 'Eibsee' }))).toEqual(['place']);
		expect(changedFields(base, form({ latitude: '47,5', longitude: '11' }))).toEqual(['place']);
		expect(
			changedFields(
				form({ latitude: '47.5', longitude: '11' }),
				form({ latitude: '47,50', longitude: '11' })
			)
		).toEqual([]);
	});

	it('ignores the order and the case of tags and the order of albums', () => {
		expect(changedFields(form(), form({ tags: ['lake', 'FAMILY'] }))).toEqual([]);
		expect(changedFields(form(), form({ tags: ['Family'] }))).toEqual(['tags']);
		expect(changedFields(form({ albums: ['a', 'b'] }), form({ albums: ['b', 'a'] }))).toEqual([]);
		expect(changedFields(form(), form({ albums: [] }))).toEqual(['albums']);
	});
});

describe('toPatch', () => {
	it('sends only the given fields with the version', () => {
		const mine = form({ caption: ' Lake ', back_text: 'ignored', place_name: 'Eibsee' });
		expect(toPatch(mine, ['caption', 'place'], 7)).toEqual({
			version: 7,
			caption: 'Lake',
			place: { name: 'Eibsee', latitude: null, longitude: null }
		});
	});

	it('sends a cleared text as null and coordinates as numbers', () => {
		const mine = form({ back_text: '', latitude: '47,5', longitude: '11' });
		expect(toPatch(mine, ['back_text', 'place'], 1)).toEqual({
			version: 1,
			back_text: null,
			place: { name: null, latitude: 47.5, longitude: 11 }
		});
	});

	it('sends tags and albums as full sets', () => {
		const mine = form({ tags: ['New'], albums: [] });
		expect(toPatch(mine, ['tags', 'albums'], 1)).toEqual({ version: 1, tags: ['New'], albums: [] });
	});
});

describe('placeProblem', () => {
	it('accepts no coordinates and both', () => {
		expect(placeProblem(form())).toBeNull();
		expect(placeProblem(form({ latitude: '47.5', longitude: '-11,2' }))).toBeNull();
	});

	it('wants both or neither', () => {
		expect(placeProblem(form({ latitude: '47.5' }))).toBe('both');
	});

	it('checks the range and numbers', () => {
		expect(placeProblem(form({ latitude: '91', longitude: '0' }))).toBe('range');
		expect(placeProblem(form({ latitude: '0', longitude: '181' }))).toBe('range');
		expect(placeProblem(form({ latitude: 'x', longitude: '0' }))).toBe('range');
	});
});

describe('conflicts', () => {
	const base = form();

	it('lists the fields both people changed to different values', () => {
		const mine = form({ caption: 'mine', own_description: 'same', date_text: 'mine' });
		const theirs = form({
			caption: 'theirs',
			own_description: 'same',
			date_text: 'theirs',
			back_text: 'theirs'
		});
		expect(conflicts(base, mine, theirs)).toEqual(['caption', 'date_text']);
	});

	it('has none if the other person saved the same', () => {
		const mine = form({ caption: 'same' });
		expect(conflicts(base, mine, form({ caption: 'same' }))).toEqual([]);
	});

	it('does not count a field that only I changed', () => {
		const mine = form({ caption: 'mine', tags: ['Family'] });
		const theirs = form({ back_text: 'theirs' });
		expect(conflicts(base, mine, theirs)).toEqual([]);
	});
});

describe('rebase', () => {
	it('keeps my changes and takes everything else from the saved photo', () => {
		const base = form();
		const mine = form({ caption: 'mine', tags: ['Family', 'Lake', 'Mine'] });
		const current = form({ caption: 'theirs', back_text: 'theirs', albums: ['a1', 'a2'] });
		const merged = rebase(base, mine, current);
		expect(merged.caption).toBe('mine');
		expect(merged.tags).toEqual(['Family', 'Lake', 'Mine']);
		expect(merged.back_text).toBe('theirs');
		expect(merged.albums).toEqual(['a1', 'a2']);
		expect(same('albums', merged, current)).toBe(true);
	});

	it('does not share arrays with its input', () => {
		const current = form();
		const merged = rebase(form(), form(), current);
		merged.tags.push('x');
		expect(current.tags).toEqual(['Family', 'Lake']);
	});
});
