<script lang="ts">
	import { Button } from '#lib/components/ui/button/index.js';
	import type { BulkAction } from '#lib/import/cards.js';
	import { m } from '#lib/paraglide/messages.js';

	let { disabled, onaction }: { disabled: boolean; onaction: (action: BulkAction) => void } =
		$props();
</script>

<Button variant="outline" class="px-3" {disabled} onclick={() => onaction('discard')}>
	{m.check_discard()}
</Button>
<Button variant="outline" class="px-3" {disabled} onclick={() => onaction('no_back')}>
	{m.check_no_back()}
</Button>
<Button variant="outline" class="px-3" {disabled} onclick={() => onaction('looks_right')}>
	{m.bulk_not_blank()}
</Button>
