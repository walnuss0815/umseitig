import { expect, test } from 'vitest';
import { filterAlbums, recentAlbums, rememberAlbums } from './recent.js';

const memory = () => {
	const data = new Map<string, string>();
	return {
		getItem: (k: string) => data.get(k) ?? null,
		setItem: (k: string, v: string) => void data.set(k, v)
	};
};

test('recent albums are per user, newest first, at most five', () => {
	const s = memory();
	rememberAlbums('u1', ['a', 'b'], s);
	rememberAlbums('u1', ['c', 'a'], s);
	expect(recentAlbums('u1', s)).toEqual(['c', 'a', 'b']);
	expect(recentAlbums('u2', s)).toEqual([]);
	rememberAlbums('u1', ['1', '2', '3', '4', '5', '6'], s);
	expect(recentAlbums('u1', s)).toHaveLength(5);
});

test('broken storage gives no recent albums', () => {
	expect(recentAlbums('u1', { getItem: () => '{oops' })).toEqual([]);
	expect(recentAlbums('u1', { getItem: () => '{"a":1}' })).toEqual([]);
});

test('a storage that refuses to write loses nothing else', () => {
	const refusing = {
		getItem: () => null,
		setItem: () => {
			throw new Error('full');
		}
	};
	expect(() => rememberAlbums('u1', ['a'], refusing)).not.toThrow();
});

test('filtering ignores case and accents, recent albums come first', () => {
	const albums = [
		{ id: '1', name: 'Urlaub 1974' },
		{ id: '2', name: 'Ärzte' },
		{ id: '3', name: 'urlaub 1980' }
	];
	expect(filterAlbums(albums, 'URL', ['3']).map((a) => a.id)).toEqual(['3', '1']);
	expect(filterAlbums(albums, 'arz', []).map((a) => a.id)).toEqual(['2']);
	expect(filterAlbums(albums, '', ['2']).map((a) => a.id)).toEqual(['2', '1', '3']);
});
