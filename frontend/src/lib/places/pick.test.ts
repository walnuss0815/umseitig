import { expect, test } from 'vitest';
import type { Candidate } from '#lib/api/client.js';
import { pick } from './pick.js';

const c = (o: Partial<Candidate>): Candidate => ({
	place_id: 1,
	name: 'Wrocław',
	country: 'PL',
	admin1: null,
	latitude: 51.1,
	longitude: 17.03333,
	population: 1,
	feature_code: 'PPLA',
	matched_name: 'Breslau',
	historic: true,
	source: 'geonames',
	match: 'exact',
	...o
});

test('an exact match keeps the typed name', () =>
	expect(pick(' Breslau ', c({}))).toEqual({
		name: 'Breslau',
		latitude: '51.1',
		longitude: '17.03333',
		alias: null
	}));

test('a prefix match takes the name that matched', () =>
	expect(pick('Bresl', c({ match: 'prefix' }))).toEqual({
		name: 'Breslau',
		latitude: '51.1',
		longitude: '17.03333',
		alias: null
	}));

test('a prefix pick on a custom place takes the matched name and offers no alias', () =>
	expect(
		pick(
			'Oma',
			c({
				place_id: 'u1',
				name: "Grandma's house",
				matched_name: "Oma's",
				source: 'custom',
				match: 'prefix'
			})
		)
	).toEqual({ name: "Oma's", latitude: '51.1', longitude: '17.03333', alias: null }));

test('a similar custom match offers the typed name as an alias', () =>
	expect(
		pick(
			'Grandmas house',
			c({
				place_id: 'u1',
				name: "Grandma's house",
				matched_name: "Grandma's house",
				source: 'custom',
				match: 'similar'
			})
		).alias
	).toEqual({ placeId: 'u1', placeName: "Grandma's house", typed: 'Grandmas house' }));

test('a similar custom place keeps the typed name and offers an alias', () =>
	expect(
		pick(
			"Grandma's place",
			c({
				place_id: 'u1',
				name: "Grandma's house",
				matched_name: "Grandma's house",
				source: 'custom',
				match: 'words'
			})
		)
	).toMatchObject({
		name: "Grandma's place",
		alias: { placeId: 'u1', placeName: "Grandma's house", typed: "Grandma's place" }
	}));

test('an exact custom alias offers nothing', () =>
	expect(pick("Oma's", c({ source: 'custom', match: 'exact' })).alias).toBeNull());
