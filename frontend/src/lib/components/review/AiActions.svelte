<script lang="ts">
	import { resolve } from '$app/paths';
	import { toast } from 'svelte-sonner';
	import { api } from '#lib/api/client.js';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';

	// What an editor can do with the AI of one album or one photo: analyse again, take back the
	// dates saved without review. `albumId` or `photoId` names the target.
	let {
		albumId,
		photoId,
		onchanged = () => {}
	}: { albumId?: string; photoId?: string; onchanged?: () => void } = $props();

	let analysing = $state(false);
	let undoing = $state(false);
	let busy = $state(false);

	async function analyse() {
		analysing = false;
		busy = true;
		try {
			const { data, error, response } = await api.POST('/ai/analyse', {
				body: albumId
					? { all: false, album_id: albumId }
					: { all: false, photo_ids: [photoId ?? ''] }
			});
			if (data) toast.success(m.ai_analyse_queued({ count: data.queued ?? 0 }));
			else toast.error(errorText(error, response));
		} catch {
			toast.error(m.error_unknown());
		} finally {
			busy = false;
		}
	}

	async function undo() {
		undoing = false;
		busy = true;
		try {
			const { data, error, response } = await api.POST('/ai/auto/undo', {
				body: albumId ? { album_id: albumId } : { photo_ids: [photoId ?? ''] }
			});
			if (data) toast.success(m.ai_undo_done({ count: data.undone ?? 0 }));
			else toast.error(errorText(error, response));
		} catch {
			toast.error(m.error_unknown());
		} finally {
			busy = false;
			onchanged();
		}
	}
</script>

<div class="flex flex-wrap gap-2">
	{#if albumId}
		<Button
			variant="outline"
			href={`${resolve('/review')}?album=${albumId}`}
			data-testid="album-review"
		>
			{m.review_start()}
		</Button>
	{/if}
	<Button
		variant="outline"
		disabled={busy}
		onclick={() => (analysing = true)}
		data-testid="analyse-again"
	>
		{m.ai_analyse_again()}
	</Button>
	{#if albumId}
		<Button
			variant="outline"
			disabled={busy}
			onclick={() => (undoing = true)}
			data-testid="undo-auto"
		>
			{m.ai_undo_auto()}
		</Button>
	{/if}
</div>

<ConfirmDialog
	open={analysing}
	title={m.ai_analyse_title()}
	description={m.ai_analyse_text()}
	confirm={m.ai_analyse_again()}
	onconfirm={analyse}
	oncancel={() => (analysing = false)}
/>
<ConfirmDialog
	open={undoing}
	title={m.ai_undo_title()}
	description={m.ai_undo_text()}
	confirm={m.ai_undo_auto()}
	onconfirm={undo}
	oncancel={() => (undoing = false)}
/>
