export const RECENT = 5;

const key = (userId: string) => `umseitig:recent-albums:${userId}`;

// The ids of the albums a person added to a photo last, newest first. The list lives in the browser.
export function recentAlbums(userId: string, storage: Pick<Storage, 'getItem'> = localStorage) {
	try {
		const ids: unknown = JSON.parse(storage.getItem(key(userId)) ?? '[]');
		return Array.isArray(ids) ? ids.filter((id): id is string => typeof id === 'string') : [];
	} catch {
		return [];
	}
}

export function rememberAlbums(
	userId: string,
	ids: string[],
	storage: Pick<Storage, 'getItem' | 'setItem'> = localStorage
): void {
	const next = [...new Set([...ids, ...recentAlbums(userId, storage)])].slice(0, RECENT);
	try {
		storage.setItem(key(userId), JSON.stringify(next));
	} catch {
		// a full or blocked storage only loses the shortcut
	}
}

const plain = (text: string) =>
	text
		.toLocaleLowerCase()
		.normalize('NFD')
		.replace(/\p{Mn}/gu, '');

// The albums whose name contains `query`, ignoring case and accents; the recently used ones first,
// in the order of `recent`, then the others as given.
export function filterAlbums<T extends { id: string; name: string }>(
	albums: T[],
	query: string,
	recent: string[]
): T[] {
	const wanted = plain(query.trim());
	const found = albums.filter((album) => plain(album.name).includes(wanted));
	const rank = (album: T) => {
		const place = recent.indexOf(album.id);
		return place < 0 ? recent.length : place;
	};
	return found.toSorted((a, b) => rank(a) - rank(b));
}
