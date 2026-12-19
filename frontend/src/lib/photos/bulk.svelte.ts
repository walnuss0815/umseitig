import { toast } from 'svelte-sonner';
import { api, type BulkSet, type PhotoRef } from '#lib/api/client.js';
import { errorText } from '#lib/errors.js';
import { m } from '#lib/paraglide/messages.js';
import type { Selection } from '#lib/selection.svelte.js';
import type { PhotoList } from './list.svelte.js';

// The bulk edits of the selected photos: one request, all or nothing.
export class PhotoBulk {
	busy = $state(false);
	// The last run went through; a dialog that closes then must not hand focus back to a button
	// that is gone.
	saved = false;
	// The ids of the photos someone else changed, when a request was refused for that.
	conflict = $state<string[] | null>(null);

	constructor(
		private list: PhotoList,
		private selection: Selection<PhotoRef>,
		private onsaved: () => void = () => {}
	) {}

	// Gives the error text for the form, or null when it went through or ended in a conflict.
	async run(set: BulkSet): Promise<string | null> {
		if (this.busy) return null;
		this.busy = true;
		this.saved = false;
		try {
			const { data, error, response } = await api.POST('/photos/bulk', {
				body: { items: this.selection.items, set }
			});
			if (!data) {
				const body = error as { detail?: string; photo_ids?: string[] } | undefined;
				if (response.status === 409 && body?.detail === 'version_conflict') {
					this.conflict = body.photo_ids ?? [];
					return null;
				}
				return errorText(error, response);
			}
			this.saved = true;
			toast.success(m.bulk_done({ count: data.items.length }));
			this.selection.clear();
			this.onsaved();
			await this.list.refresh();
			return null;
		} catch {
			return m.error_unknown();
		} finally {
			this.busy = false;
		}
	}

	// After a conflict: the fresh versions replace the selected ones (the selection syncs with the
	// list), so the same action can be tried again.
	async reload() {
		this.conflict = null;
		await this.list.refresh();
	}
}
