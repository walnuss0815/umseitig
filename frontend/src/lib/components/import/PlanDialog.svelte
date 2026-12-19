<script lang="ts">
	import ConfirmDialog from '#lib/components/import/ConfirmDialog.svelte';
	import type { ImportActions } from '#lib/import/actions.svelte.js';
	import { m } from '#lib/paraglide/messages.js';

	let { ops }: { ops: ImportActions } = $props();
</script>

<ConfirmDialog
	open={ops.plan !== null}
	title={ops.plan?.title ?? ''}
	description={ops.plan
		? m.discard_many_text({ photos: ops.plan.photos, backs: ops.plan.backs })
		: ''}
	confirm={ops.plan?.confirm ?? ''}
	destructive
	onconfirm={() => {
		const next = ops.plan;
		ops.plan = null;
		next?.run();
	}}
	oncancel={() => (ops.plan = null)}
/>
