<script lang="ts">
	import type { HTMLTextareaAttributes } from 'svelte/elements';
	import { Label } from '#lib/components/ui/label/index.js';

	let {
		label,
		value = $bindable(''),
		...rest
	}: { label: string; value?: string } & Omit<HTMLTextareaAttributes, 'value'> = $props();

	const id = $props.id();
</script>

<div class="grid gap-2">
	<Label for={id}>{label}</Label>
	<textarea
		{id}
		bind:value
		rows="3"
		class="min-h-20 w-full rounded-lg border border-input bg-transparent px-2.5 py-2 text-base transition-colors outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50 md:text-sm dark:bg-input/30"
		{...rest}></textarea>
</div>
