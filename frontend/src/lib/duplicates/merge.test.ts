import { describe, expect, it } from 'vitest';
import type { PhotoOut } from '#lib/api/client.js';
import {
	blockingIds,
	conflictFields,
	mergeBody,
	pairAction,
	staleRefusal,
	suggestedSide
} from './merge.js';

const side = (id: string) => ({
	id,
	rotation: 0,
	crop: null,
	crop_origin: 'auto',
	edit_version: 0
});

const photo = (id: string, patch: Partial<PhotoOut> = {}): PhotoOut => ({
	id,
	version: 2,
	own_description: null,
	back_text: null,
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
	front: side(`f-${id}`),
	back: null,
	albums: [],
	tags: [],
	deleted_at: null,
	origins: {},
	...patch
});

describe('conflictFields', () => {
	it('is empty when one side has nothing, or both have the same', () => {
		expect(conflictFields(photo('a'), photo('b', { caption: 'Lake' }))).toEqual([]);
		expect(conflictFields(photo('a', { caption: 'Lake' }), photo('b'))).toEqual([]);
		expect(
			conflictFields(photo('a', { caption: 'Lake' }), photo('b', { caption: 'Lake' }))
		).toEqual([]);
		expect(conflictFields(photo('a', { caption: '' }), photo('b', { caption: 'Lake' }))).toEqual(
			[]
		);
	});

	it('lists the fields both have and that differ, in the order of the dialog', () => {
		const a = photo('a', { caption: 'Lake', back_text: 'Garmisch', own_description: 'Summer' });
		const b = photo('b', { caption: 'Sea', back_text: 'Garmisch', own_description: 'Winter' });
		expect(conflictFields(a, b)).toEqual(['caption', 'own_description']);
	});

	it('compares a date and a place as a whole', () => {
		const date = { date_value: '1974-06-01T00:00:00', date_precision: 'day', date_text: '1.6.74' };
		const a = photo('a', date);
		expect(conflictFields(a, photo('b', date))).toEqual([]);
		expect(conflictFields(a, photo('b', { ...date, date_precision: 'month' }))).toEqual(['date']);
		// a date only as text counts as a date
		expect(conflictFields(photo('a', { date_text: 'Summer' }), photo('b', date))).toEqual(['date']);

		const place = { place_name: 'Garmisch', latitude: 47.5, longitude: 11.1 };
		expect(conflictFields(photo('a', place), photo('b', place))).toEqual([]);
		expect(
			conflictFields(photo('a', place), photo('b', { ...place, place_name: 'Munich' }))
		).toEqual(['place']);
		expect(conflictFields(photo('a', place), photo('b'))).toEqual([]);
	});

	it('asks for the back whenever both have one', () => {
		const a = photo('a', { back: side('x') });
		expect(conflictFields(a, photo('b', { back: side('y') }))).toEqual(['back']);
		expect(conflictFields(a, photo('b'))).toEqual([]);
	});
});

describe('mergeBody', () => {
	const a = photo('a', { version: 4, caption: 'Lake', back: side('x') });
	const b = photo('b', { version: 7, caption: 'Sea', back: side('y') });

	it('names the keeper, sends both versions and picks for the clashing fields only', () => {
		expect(mergeBody({ a, b }, 'b', { caption: 'other', back: 'keep', place: 'other' })).toEqual({
			keep: 'b',
			versions: { a: 4, b: 7 },
			choices: { caption: 'other', back: 'keep' }
		});
	});

	it('keeps the keeper’s value where nothing was picked', () => {
		expect(mergeBody({ a, b }, 'a', {}).choices).toEqual({ caption: 'keep', back: 'keep' });
	});

	it('sends no choices where nothing clashes', () => {
		expect(
			mergeBody({ a: photo('a'), b: photo('b', { caption: 'Sea' }) }, 'a', {}).choices
		).toEqual({});
	});
});

describe('suggestedSide', () => {
	it('is the suggested photo, else the left one', () => {
		const a = photo('a');
		const b = photo('b');
		expect(suggestedSide({ a, b, suggested_keep: 'b' })).toBe('b');
		expect(suggestedSide({ a, b, suggested_keep: 'a' })).toBe('a');
		expect(suggestedSide({ a, b, suggested_keep: null })).toBe('a');
	});
});

describe('pairAction', () => {
	// `on` lists what `closest` finds from the target; `tag` is the target's element
	const press = (
		key: string,
		extra: Partial<KeyboardEvent> = {},
		on: string[] = [],
		tag = 'BODY'
	) =>
		({
			key,
			ctrlKey: false,
			altKey: false,
			metaKey: false,
			shiftKey: false,
			repeat: false,
			defaultPrevented: false,
			target: {
				tagName: tag,
				closest: (selector: string) =>
					selector
						.split(',')
						.map((part) => part.trim())
						.some((part) => on.includes(part))
						? {}
						: null
			},
			...extra
		}) as unknown as KeyboardEvent;
	const inMain = (key: string, on: string[] = [], extra: Partial<KeyboardEvent> = {}) =>
		press(key, extra, ['main', ...on], 'DIV');

	it('maps the arrows, Enter and N', () => {
		expect(pairAction(press('ArrowLeft'))).toBe('a');
		expect(pairAction(press('ArrowRight'))).toBe('b');
		expect(pairAction(press('Enter'))).toBe('merge');
		expect(pairAction(press('n'))).toBe('not');
		expect(pairAction(press('N', { shiftKey: true }))).toBeNull();
		expect(pairAction(press('x'))).toBeNull();
	});

	it('leaves modifier keys, typing, repeats and controls alone', () => {
		expect(pairAction(press('n', { ctrlKey: true }))).toBeNull();
		expect(pairAction(inMain('n', ['textarea']))).toBeNull();
		expect(pairAction(inMain('n', ['input:not([type=radio])']))).toBeNull();
		expect(pairAction(press('Enter', { repeat: true }))).toBeNull();
		expect(pairAction(press('Enter', { defaultPrevented: true }))).toBeNull();
		expect(pairAction(inMain('Enter', ['button']))).toBeNull();
		expect(pairAction(inMain('ArrowLeft', ['button']))).toBe('a');
	});

	it('takes part from a radio button inside the page', () => {
		expect(pairAction(inMain('Enter'))).toBe('merge');
	});

	it('leaves menus, dialogs and lists alone, and what is outside the page', () => {
		for (const role of ['[role=menu]', '[role=dialog]', '[role=listbox]']) {
			expect(pairAction(inMain('n', [role]))).toBeNull();
			expect(pairAction(inMain('ArrowLeft', [role]))).toBeNull();
			expect(pairAction(press('Enter', {}, [role]))).toBeNull();
		}
		// the header and the navigation are not the page
		expect(pairAction(press('n', {}, [], 'DIV'))).toBeNull();
	});
});

describe('blockingIds', () => {
	it('reads the photos of the later merges from the merged_since refusal', () => {
		expect(blockingIds({ detail: 'merged_since', photo_ids: ['p1', 'p2'], side_ids: [] })).toEqual([
			'p1',
			'p2'
		]);
		expect(blockingIds(undefined)).toEqual([]);
		expect(blockingIds({ detail: 'merged_since', photo_ids: 'p1' })).toEqual([]);
	});

	it('ignores other refusals that name photos', () => {
		expect(blockingIds({ detail: 'not_in_trash', photo_ids: ['p1'], side_ids: [] })).toEqual([]);
		expect(blockingIds({ detail: 'version_conflict', photo_ids: ['p1'], side_ids: [] })).toEqual(
			[]
		);
	});
});

describe('staleRefusal', () => {
	const answer = (status: number) => ({ status }) as Response;

	it('is a pair that is gone, decided, or has fields that now need a choice', () => {
		expect(staleRefusal(answer(404), { detail: 'not_found' })).toBe(true);
		expect(staleRefusal(answer(409), { detail: 'version_conflict' })).toBe(true);
		expect(staleRefusal(answer(409), { detail: 'not_open' })).toBe(true);
		expect(staleRefusal(answer(422), { detail: 'choice_required', fields: ['caption'] })).toBe(
			true
		);
	});

	it('is not any other refusal', () => {
		expect(staleRefusal(answer(422), { detail: 'invalid_keep' })).toBe(false);
		expect(staleRefusal(answer(422), { detail: [{ loc: ['body'] }] })).toBe(false);
		expect(staleRefusal(answer(500), undefined)).toBe(false);
	});
});
