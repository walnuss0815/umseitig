import { expect, test } from 'vitest';
import { hasFilter, parseQuery, queryParams, queryString } from './query.js';

test('the URL query round-trips through the filters', () => {
	const query = { album_id: 'a1', tag_id: 't1', undated: true, crop_check: true };
	const text = queryString(query);
	expect(text).toBe('?album_id=a1&tag_id=t1&undated=1&crop_check=1');
	expect(parseQuery(new URLSearchParams(text))).toEqual(query);
});

test('no filters give an empty query string', () => {
	expect(queryString({})).toBe('');
	expect(queryString({ undated: false })).toBe('');
	expect(hasFilter({ undated: false })).toBe(false);
	expect(hasFilter({ tag_id: 't' })).toBe(true);
});

test('unknown parameters and other flag values are ignored', () => {
	const params = new URLSearchParams('undated=0&crop_check=true&album_id=&x=1&tag_id=t');
	expect(parseQuery(params)).toEqual({ tag_id: 't' });
	expect(queryParams({ tag_id: 't' }).toString()).toBe('tag_id=t');
});
