import { expect, test } from 'vitest';
import { aliasOffer } from './alias.js';

const place = (origin: string, name: string) => ({
	field: 'place',
	origin,
	value: { name, source: 'custom', place_id: 'p1', custom_name: "Grandma's house" }
});

test('a model reading that matched a custom place under another name offers an alias', () =>
	expect(aliasOffer(place('model', "Grandma's place"))).toEqual({
		placeId: 'p1',
		placeName: "Grandma's house",
		typed: "Grandma's place"
	}));

test('an exact lookup offers nothing', () =>
	expect(aliasOffer(place('lookup', "Grandma's place"))).toBeNull());

test('the same name offers nothing, whatever the case', () =>
	expect(aliasOffer(place('model', " GRANDMA'S house "))).toBeNull());

test('other fields and other sources offer nothing', () => {
	expect(aliasOffer({ ...place('model', 'x'), field: 'date' })).toBeNull();
	expect(
		aliasOffer({ field: 'place', origin: 'model', value: { name: 'x', source: 'geonames' } })
	).toBeNull();
});

test('a name that is already a name of the place offers nothing, apostrophes folded', () => {
	expect(aliasOffer(place('model', 'Grandma’s House'))).toBeNull();
	expect(aliasOffer(place('model', 'Grandma´s house'))).toBeNull();
	expect(aliasOffer(place('model', "Oma's"), ["Oma's"])).toBeNull();
	expect(aliasOffer(place('model', 'Oma’s'), ["Oma's"])).toBeNull();
	expect(aliasOffer(place('model', 'Omi'), ["Oma's"])).not.toBeNull();
});
