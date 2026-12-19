import { SvelteMap } from 'svelte/reactivity';
import type { BulkItem, LoadOut, PairOut, SideOut } from '#lib/api/client.js';

// What the bulk request accepts at most.
export const BULK_LIMIT = 1000;

export type BulkAction = 'discard' | 'no_back' | 'looks_right';

// What a checkbox stands for: `id` is the photo id of a pair or the side id of a waiting back.
export type Selectable = { id: string; item: BulkItem };

export const pairCard = (pair: PairOut): Selectable => ({
	id: pair.photo_id,
	item: { photo_id: pair.photo_id, version: pair.version }
});
export const backCard = (side: SideOut): Selectable => ({
	id: side.id,
	item: { side_id: side.id }
});
export const loadCards = (load: LoadOut) => [
	...load.pairs.map(pairCard),
	...load.waiting_backs.map(backCard)
];

// The selected cards with what the client saw of them, as the bulk request wants it.
export class Selection {
	#items = new SvelteMap<string, BulkItem>();
	#anchor: string | null = null;

	get count() {
		return this.#items.size;
	}

	get items(): BulkItem[] {
		return [...this.#items.values()];
	}

	get first(): string {
		return this.#items.keys().next().value ?? '';
	}

	get photos() {
		return this.items.filter((item) => 'photo_id' in item).length;
	}

	has(id: string) {
		return this.#items.has(id);
	}

	set(cards: Selectable[], on: boolean) {
		for (const card of cards) {
			if (on) this.#items.set(card.id, card.item);
			else this.#items.delete(card.id);
		}
	}

	// With `range` (shift-click) the cards between the last toggled one and this one follow it.
	toggle(card: Selectable, order: Selectable[], range = false) {
		const from = order.findIndex((c) => c.id === this.#anchor);
		const to = order.findIndex((c) => c.id === card.id);
		const span =
			range && from >= 0 && to >= 0
				? order.slice(Math.min(from, to), Math.max(from, to) + 1)
				: [card];
		this.set(span, !this.has(card.id));
		this.#anchor = card.id;
	}

	// Against freshly loaded data: forgets cards that are gone and takes over what the data says
	// now (a changed version must not cause a needless conflict).
	sync(cards: Selectable[]) {
		const now = new SvelteMap(cards.map((card) => [card.id, card.item]));
		for (const id of [...this.#items.keys()]) {
			const item = now.get(id);
			if (item) this.#items.set(id, item);
			else this.#items.delete(id);
		}
	}

	clear() {
		this.#items.clear();
		this.#anchor = null;
	}
}
