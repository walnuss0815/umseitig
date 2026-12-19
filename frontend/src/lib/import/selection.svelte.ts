import { SvelteMap } from 'svelte/reactivity';
import type { BulkItem } from '#lib/api/client.js';

export type BulkAction = 'discard' | 'no_back' | 'looks_right';

// What a checkbox stands for: `id` is the photo id of a pair or the side id of a waiting back.
export type Selectable = { id: string; item: BulkItem };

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

	clear() {
		this.#items.clear();
		this.#anchor = null;
	}
}
