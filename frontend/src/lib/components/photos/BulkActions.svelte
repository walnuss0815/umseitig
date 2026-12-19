<script lang="ts">
	import ChevronUpIcon from '@lucide/svelte/icons/chevron-up';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as DropdownMenu from '#lib/components/ui/dropdown-menu/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { BulkKind } from '#lib/photos/fields.js';

	let {
		disabled,
		onopen,
		onrotate,
		ontrash
	}: {
		disabled: boolean;
		onopen: (kind: BulkKind) => void;
		onrotate: (degrees: 90 | 180 | 270) => void;
		ontrash: () => void;
	} = $props();
</script>

{#snippet menu(label: string, items: { label: string; run: () => void }[])}
	<DropdownMenu.Root>
		<DropdownMenu.Trigger {disabled}>
			{#snippet child({ props })}
				<Button {...props} variant="outline" class="px-3">
					{label}
					<ChevronUpIcon aria-hidden="true" />
				</Button>
			{/snippet}
		</DropdownMenu.Trigger>
		<DropdownMenu.Content align="start" side="top">
			{#each items as item (item.label)}
				<DropdownMenu.Item onSelect={item.run}>{item.label}</DropdownMenu.Item>
			{/each}
		</DropdownMenu.Content>
	</DropdownMenu.Root>
{/snippet}

<Button variant="outline" class="px-3" {disabled} onclick={() => onopen('date')}>
	{m.bulk_date()}
</Button>
<Button variant="outline" class="px-3" {disabled} onclick={() => onopen('place')}>
	{m.bulk_place()}
</Button>
{@render menu(m.bulk_tags(), [
	{ label: m.bulk_tags_add(), run: () => onopen('tags_add') },
	{ label: m.bulk_tags_remove(), run: () => onopen('tags_remove') }
])}
{@render menu(m.bulk_album(), [
	{ label: m.bulk_album_add(), run: () => onopen('album_add') },
	{ label: m.bulk_album_remove(), run: () => onopen('album_remove') }
])}
{@render menu(m.bulk_rotate(), [
	{ label: m.bulk_rotate_90(), run: () => onrotate(90) },
	{ label: m.bulk_rotate_180(), run: () => onrotate(180) },
	{ label: m.bulk_rotate_270(), run: () => onrotate(270) }
])}
<Button variant="destructive" class="px-3" {disabled} onclick={ontrash}>
	{m.bulk_trash()}
</Button>
