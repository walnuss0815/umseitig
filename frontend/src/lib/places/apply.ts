import { api, type AlbumRef, type OldPlace } from '#lib/api/client.js';

export type Refusal = { error: unknown; response: Response };

// Rounds of at most 1000 photos until none is left; every round is one batch that can be undone.
// A round that changes nothing ends it too (photos locked by someone else would repeat for ever);
// `left` is what the last round said was still to do.
export async function applyPlace(placeId: string, old: OldPlace) {
	const done = {
		batches: [] as string[],
		changed: 0,
		left: 0,
		albums: [] as AlbumRef[],
		refused: null as Refusal | null,
		// the request itself failed: the rounds before it are done all the same
		failed: false
	};
	try {
		for (;;) {
			const { data, error, response } = await api.POST('/custom-places/{place_id}/apply', {
				params: { path: { place_id: placeId } },
				body: { old }
			});
			if (!data) {
				done.refused = { error, response };
				return done;
			}
			if (data.batch_id) done.batches.push(data.batch_id);
			done.changed += data.changed;
			done.left = data.remaining;
			done.albums = data.albums;
			if (data.remaining === 0 || data.changed === 0) return done;
		}
	} catch {
		done.failed = true;
		return done;
	}
}

// Newest batch first; stops at the first one that is refused.
export async function undoBatches(batches: string[]): Promise<Refusal | null> {
	for (const batch_id of [...batches].reverse()) {
		const { error, response } = await api.POST('/changes/{batch_id}/undo', {
			params: { path: { batch_id } }
		});
		if (!response.ok) return { error, response };
	}
	return null;
}
