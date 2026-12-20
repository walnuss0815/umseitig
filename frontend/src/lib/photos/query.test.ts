import { expect, test } from 'vitest';
import { hasFilter, parseQuery, queryParams, queryString } from './query.js';

test('the URL query round-trips through the filters', () => {
	const query = { album_id: 'a1', tag_id: 't1', undated: true, crop_check: true, rescan: true };
	const text = queryString(query);
	expect(text).toBe('?album_id=a1&tag_id=t1&undated=1&crop_check=1&rescan=1');
	expect(parseQuery(new URLSearchParams(text))).toEqual(query);
});

test('the suggestion filters survive the URL', () => {
	const query = { open_suggestions: true, auto_dates: true };
	expect(queryString(query)).toBe('?open_suggestions=1&auto_dates=1');
	expect(parseQuery(new URLSearchParams('open_suggestions=1&auto_dates=1'))).toEqual(query);
	expect(hasFilter({ auto_dates: true })).toBe(true);
});

test('exported and not exported both survive the URL, anything else is no filter', () => {
	expect(queryString({ exported: true })).toBe('?exported=1');
	expect(queryString({ exported: false })).toBe('?exported=0');
	expect(hasFilter({ exported: false })).toBe(true);
	expect(parseQuery(new URLSearchParams('exported=0'))).toEqual({ exported: false });
	expect(parseQuery(new URLSearchParams('exported=1'))).toEqual({ exported: true });
	expect(parseQuery(new URLSearchParams('exported=yes'))).toEqual({});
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
