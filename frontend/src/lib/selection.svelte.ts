import { SvelteMap } from 'svelte/reactivity';

// What the bulk requests accept at most.
export const BULK_LIMIT = 1000;

// What a checkbox stands for: `id` identifies the card, `item` is what the bulk request needs.
export type Selectable<T> = { id: string; item: T };

// The selected cards with what the client saw of them, as the bulk request wants it.
export class Selection<T> {
	#items = new SvelteMap<string, T>();
	#anchor: string | null = null;

	get count() {
		return this.#items.size;
	}

	get items(): T[] {
		return [...this.#items.values()];
	}

	get first(): string {
		return this.#items.keys().next().value ?? '';
	}

	has(id: string) {
		return this.#items.has(id);
	}

	set(cards: Selectable<T>[], on: boolean) {
		for (const card of cards) {
			if (on) this.#items.set(card.id, card.item);
			else this.#items.delete(card.id);
		}
	}

	// With `range` (shift-click) the cards between the last toggled one and this one follow it.
	toggle(card: Selectable<T>, order: Selectable<T>[], range = false) {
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
	sync(cards: Selectable<T>[]) {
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

// The lower-case key of a keydown meant for the page: not with a modifier, not typed into a field.
export function pageKey(event: KeyboardEvent): string | null {
	if (event.ctrlKey || event.altKey || event.metaKey) return null;
	if ((event.target as HTMLElement).closest('input, textarea, select, [contenteditable]')) {
		return null;
	}
	return event.key.toLowerCase();
}
