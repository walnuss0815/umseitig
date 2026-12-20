<script lang="ts">
	import type { QualityOut } from '#lib/api/client.js';
	import { m } from '#lib/paraglide/messages.js';

	let { quality }: { quality: QualityOut } = $props();

	const rows = $derived([
		{ key: 'sharpness', label: m.quality_sharpness(), value: quality.sharpness },
		{ key: 'exposure', label: m.quality_exposure(), value: quality.exposure },
		{ key: 'resolution', label: m.quality_resolution(), value: quality.resolution },
		{ key: 'total', label: m.quality_total(), value: quality.total }
	]);
</script>

<ul class="grid gap-1.5" data-testid="quality">
	{#each rows as row (row.key)}
		<li class="grid gap-0.5 text-xs {row.key === 'total' ? 'font-medium' : ''}">
			<span class="flex justify-between gap-2">
				<span>{row.label}</span>
				<span data-testid="quality-{row.key}-value">{Math.round(row.value)}</span>
			</span>
			<span
				role="meter"
				aria-label={row.label}
				aria-valuemin={0}
				aria-valuemax={100}
				aria-valuenow={Math.round(row.value)}
				class="block h-1.5 overflow-hidden rounded-full bg-muted"
			>
				<span
					class="block h-full rounded-full {row.value < 40 ? 'bg-destructive' : 'bg-primary'}"
					style="width: {Math.min(100, Math.max(0, row.value))}%"
				></span>
			</span>
		</li>
	{/each}
</ul>
