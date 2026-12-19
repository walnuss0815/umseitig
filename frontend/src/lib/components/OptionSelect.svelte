<script lang="ts">
	import * as Select from '#lib/components/ui/select/index.js';
	import { Label } from '#lib/components/ui/label/index.js';

	let {
		label,
		options,
		value = $bindable(''),
		onchange
	}: {
		label: string;
		options: { value: string; label: string }[];
		value?: string;
		onchange?: (value: string) => void;
	} = $props();

	const id = $props.id();
</script>

<div class="grid gap-2">
	<Label for={id}>{label}</Label>
	<Select.Root type="single" bind:value onValueChange={onchange}>
		<!-- 44 px tall on phones -->
		<Select.Trigger {id} class="w-full data-[size=default]:h-11 md:data-[size=default]:h-8">
			{options.find((option) => option.value === value)?.label}
		</Select.Trigger>
		<Select.Content>
			{#each options as option (option.value)}
				<Select.Item value={option.value} label={option.label} />
			{/each}
		</Select.Content>
	</Select.Root>
</div>
