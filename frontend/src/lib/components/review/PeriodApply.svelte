<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { api } from '#lib/api/client.js';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';

	// "Date every undated photo of the album with the album's period", in one step that can be undone.
	let {
		albumId,
		version,
		period,
		onchanged
	}: {
		albumId: string;
		version: number;
		period: string;
		// after the request, whatever its result: the album and its photos may have changed
		onchanged: () => void;
	} = $props();

	let asking = $state(false);
	let busy = $state(false);

	async function apply() {
		asking = false;
		busy = true;
		try {
			const { data, error, response } = await api.POST('/albums/{album_id}/period/apply', {
				params: { path: { album_id: albumId } },
				body: { version }
			});
			if (data) toast.success(m.review_period_applied({ count: data.changed }));
			else toast.error(errorText(error, response));
		} catch {
			toast.error(m.error_unknown());
		} finally {
			busy = false;
			onchanged();
		}
	}
</script>

<Button
	variant="outline"
	disabled={busy}
	onclick={() => (asking = true)}
	data-testid="apply-period"
>
	{m.review_period_apply()}
</Button>
<ConfirmDialog
	open={asking}
	title={m.review_period_title({ period })}
	description={m.review_period_text()}
	confirm={m.review_period_confirm()}
	onconfirm={apply}
	oncancel={() => (asking = false)}
/>
