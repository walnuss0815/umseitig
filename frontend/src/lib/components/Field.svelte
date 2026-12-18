<script lang="ts">
	import type { HTMLInputAttributes } from 'svelte/elements';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Label } from '#lib/components/ui/label/index.js';

	let {
		label,
		value = $bindable(''),
		...rest
	}: { label: string; value?: string } & Omit<HTMLInputAttributes, 'value' | 'type' | 'files'> & {
			type?: 'text' | 'email' | 'password';
		} = $props();

	const id = $props.id();
</script>

<div class="grid gap-2">
	<Label for={id}>{label}</Label>
	<Input {id} bind:value {...rest} />
</div>
