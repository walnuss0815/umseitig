import { tick } from 'svelte';
import { toast } from 'svelte-sonner';
import { api, type LoadOut, type SessionOut } from '#lib/api/client.js';
import { errorText } from '#lib/errors.js';
import { m } from '#lib/paraglide/messages.js';
import { Selection, type BulkAction, type Selectable } from './selection.svelte.js';

// A pending "discard" of several images, waiting for the confirm dialog.
export type Plan = {
	title: string;
	confirm: string;
	photos: number;
	backs: number;
	run: () => unknown;
};

export const cardEls = () => Array.from(document.querySelectorAll<HTMLElement>('[data-card]'));

// What the import check and the session view share: the selection, the actions on it and the
// "busy until the reload is done" rule. `refresh` loads the page's data again.
export class ImportActions {
	readonly selection = new Selection();
	busy = $state(false);
	plan = $state<Plan | null>(null);
	heading: HTMLElement | undefined;

	constructor(private refresh: () => Promise<unknown>) {}

	// Reloads and puts focus back on the card `id` or its neighbour, else the heading.
	async reload(id = '') {
		this.selection.clear();
		const index = cardEls().findIndex((card) => card.dataset.card === id);
		await this.refresh();
		await tick();
		const now = cardEls();
		(
			now.find((card) => card.dataset.card === id) ??
			now[Math.min(index, now.length - 1)] ??
			this.heading
		)?.focus({ preventScroll: true });
	}

	async run(id: string, call: () => Promise<{ error?: unknown; response: Response }>) {
		if (this.busy) return;
		this.busy = true;
		try {
			const { error, response } = await call();
			if (error) {
				// a stale view also answers 404 once a shift replaced its photos
				toast.error(
					response.status === 404 ? m.error_version_conflict() : errorText(error, response)
				);
			}
		} catch {
			toast.error(m.error_unknown());
		}
		try {
			await this.reload(id);
		} finally {
			this.busy = false;
		}
	}

	bulk(action: BulkAction) {
		const items = this.selection.items;
		return this.run(this.selection.first, async () => {
			const result = await api.POST('/pairs/bulk', { body: { action, items } });
			if (result.data) {
				const { changed } = result.data;
				if (action === 'looks_right' && changed === 0) toast.info(m.bulk_nothing());
				else toast.success(m.bulk_done({ count: changed }));
			}
			return result;
		});
	}

	planSelected() {
		const photos = this.selection.photos;
		this.plan = {
			title: m.discard_selected_title(),
			confirm: m.check_discard(),
			photos,
			backs: this.selection.count - photos,
			run: () => this.bulk('discard')
		};
	}

	planAll(session: SessionOut, load?: LoadOut) {
		const loads = load ? [load] : session.loads;
		this.plan = {
			title: m.discard_all_title(),
			confirm: m.discard_all(),
			photos: loads.reduce((sum, l) => sum + l.pairs.length, 0),
			backs: loads.reduce((sum, l) => sum + l.waiting_backs.length, 0),
			run: () =>
				this.run('', () =>
					api.POST('/loads/discard-all', { body: { session_id: session.id, number: load?.number } })
				)
		};
	}

	clearSelection() {
		this.selection.clear();
		this.heading?.focus();
	}

	// For a keydown on a card: "x" toggles the card and gives null. Any other key is given back
	// unless it is not for the page (a modifier, a running action, typing in a field).
	key(event: KeyboardEvent, card: Selectable, order: Selectable[]): string | null {
		if (event.ctrlKey || event.altKey || event.metaKey || this.busy) return null;
		if ((event.target as HTMLElement).closest('input, textarea, select, [contenteditable]')) {
			return null;
		}
		const key = event.key.toLowerCase();
		if (key !== 'x') return key;
		this.selection.toggle(card, order);
		event.preventDefault();
		return null;
	}
}
