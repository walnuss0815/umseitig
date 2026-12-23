import { toast } from 'svelte-sonner';
import { api, type SuggestionOut } from '#lib/api/client.js';
import { errorText } from '#lib/errors.js';
import { m } from '#lib/paraglide/messages.js';

type Offer = { placeId: string; placeName: string; typed: string };

// Names are the same when they differ only in case, padding or the kind of apostrophe.
const fold = (text: string) =>
	text
		.replace(/[\u2019\u02bc\u2018`\u00b4]/g, "'")
		.trim()
		.toLowerCase();

// A model reading that matched a custom place under another name: only a person can say that the
// name is one more name of the place. `aliases` are the names it has already.
export function aliasOffer(
	s: Pick<SuggestionOut, 'field' | 'origin' | 'value'>,
	aliases: string[] = []
): Offer | null {
	if (s.field !== 'place' || s.origin !== 'model') return null;
	const v = s.value as Record<string, unknown> | null;
	if (!v || v.source !== 'custom') return null;
	const { name, custom_name: custom, place_id: id } = v;
	if (typeof name !== 'string' || typeof custom !== 'string' || typeof id !== 'string') return null;
	if ([custom, ...aliases].some((known) => fold(known) === fold(name))) return null;
	return { placeId: id, placeName: custom, typed: name.trim() };
}

// Saves `typed` as one more name of the place; whether it was saved.
export async function saveAlias(offer: Offer): Promise<boolean> {
	try {
		const { error, response } = await api.POST('/custom-places/{place_id}/aliases', {
			params: { path: { place_id: offer.placeId } },
			body: { alias: offer.typed }
		});
		if (response.ok) {
			toast.success(m.places_alias_saved({ typed: offer.typed, place: offer.placeName }));
			return true;
		}
		toast.error(errorText(error, response));
	} catch {
		toast.error(m.error_unknown());
	}
	return false;
}

// After an accept: the accepted row has left the list, so the offer is a toast.
export async function offerAlias(s: Pick<SuggestionOut, 'field' | 'origin' | 'value'>) {
	const first = aliasOffer(s);
	if (!first) return;
	let known: string[] = [];
	try {
		const { data } = await api.GET('/custom-places');
		known = data?.find((place) => place.id === first.placeId)?.aliases ?? [];
	} catch {
		// the offer is an extra: without the list it is made as it is
	}
	const offer = aliasOffer(s, known);
	if (!offer) return;
	toast(m.places_remember_alias({ typed: offer.typed, place: offer.placeName }), {
		duration: 15_000,
		action: { label: m.places_remember(), onClick: () => void saveAlias(offer) }
	});
}
