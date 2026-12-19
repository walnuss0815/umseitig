<script lang="ts">
	import type { HTMLInputAttributes } from 'svelte/elements';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Label } from '#lib/components/ui/label/index.js';

	let {
		label,
		hint,
		error,
		value = $bindable(''),
		...rest
	}: { label: string; hint?: string; error?: string; value?: string } & Omit<
		HTMLInputAttributes,
		'value' | 'type' | 'files'
	> & {
			type?: 'text' | 'email' | 'password';
		} = $props();

	const id = $props.id();
	// the hint and the error describe the field, next to what the caller names
	const describedby = $derived(
		[hint ? `${id}-hint` : null, error ? `${id}-error` : null, rest['aria-describedby']]
			.filter(Boolean)
			.join(' ') || undefined
	);
</script>

<div class="grid gap-2">
	<Label for={id}>{label}</Label>
	<Input
		{id}
		bind:value
		{...rest}
		aria-describedby={describedby}
		aria-invalid={error ? true : rest['aria-invalid']}
	/>
	{#if hint}
		<p id="{id}-hint" class="text-sm text-muted-foreground">{hint}</p>
	{/if}
	{#if error}
		<p id="{id}-error" class="text-sm text-destructive">{error}</p>
	{/if}
</div>
