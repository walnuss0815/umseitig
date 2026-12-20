// The grid filters. The URL query uses the parameter names of `GET /photos`, so the photo page can
// hand the same query on to the API for its previous/next.
export type PhotoQuery = {
	album_id?: string;
	tag_id?: string;
	undated?: boolean;
	crop_check?: boolean;
	// sent to any target or to none; absent shows both
	exported?: boolean;
	rescan?: boolean;
	// photos with suggestions nobody decided yet, and dates that were saved without review
	open_suggestions?: boolean;
	auto_dates?: boolean;
};

const FLAGS = ['undated', 'crop_check', 'rescan', 'open_suggestions', 'auto_dates'] as const;
const IDS = ['album_id', 'tag_id'] as const;

export function parseQuery(params: URLSearchParams): PhotoQuery {
	const query: PhotoQuery = {};
	for (const key of IDS) {
		const value = params.get(key);
		if (value) query[key] = value;
	}
	for (const key of FLAGS) {
		if (params.get(key) === '1') query[key] = true;
	}
	const exported = params.get('exported');
	if (exported === '1' || exported === '0') query.exported = exported === '1';
	return query;
}

export function queryParams(query: PhotoQuery): URLSearchParams {
	const params = new URLSearchParams();
	for (const key of IDS) {
		const value = query[key];
		if (value) params.set(key, value);
	}
	for (const key of FLAGS) {
		if (query[key]) params.set(key, '1');
	}
	if (query.exported !== undefined) params.set('exported', query.exported ? '1' : '0');
	return params;
}

// "" without filters, else "?album_id=…": for links that keep the filters.
export function queryString(query: PhotoQuery): string {
	const text = queryParams(query).toString();
	return text ? `?${text}` : '';
}

export const hasFilter = (query: PhotoQuery) => queryParams(query).size > 0;
