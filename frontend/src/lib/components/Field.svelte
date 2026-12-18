<script lang="ts">
	import type { HTMLInputAttributes } from 'svelte/elements';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Label } from '#lib/components/ui/label/index.js';

	let {
		label,
		hint,
		value = $bindable(''),
		...rest
	}: { label: string; hint?: string; value?: string } & Omit<
		HTMLInputAttributes,
		'value' | 'type' | 'files'
	> & {
			type?: 'text' | 'email' | 'password';
		} = $props();

	const id = $props.id();
</script>

<div class="grid gap-2">
	<Label for={id}>{label}</Label>
	<Input {id} bind:value aria-describedby={hint ? `${id}-hint` : undefined} {...rest} />
	{#if hint}
		<p id="{id}-hint" class="text-sm text-muted-foreground">{hint}</p>
	{/if}
</div>
