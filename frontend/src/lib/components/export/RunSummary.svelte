<script lang="ts">
	import type { RunOut } from '#lib/api/client.js';
	import { Badge, type BadgeVariant } from '#lib/components/ui/badge/index.js';
	import { codeText } from '#lib/errors.js';
	import {
		countsText,
		formatWhen,
		handled,
		isOpen,
		STATE_LABELS,
		total
	} from '#lib/export/runs.js';
	import { m } from '#lib/paraglide/messages.js';

	let { run }: { run: RunOut } = $props();

	const VARIANTS: Record<string, BadgeVariant> = {
		waiting: 'secondary',
		running: 'secondary',
		done: 'default',
		failed: 'destructive'
	};
	const label = $derived((STATE_LABELS[run.state] ?? m.error_unknown)());
	const done = $derived(handled(run.counts));
	const all = $derived(total(run.counts));
</script>

<div class="grid gap-2" data-testid="run" data-state={run.state}>
	<div class="flex flex-wrap items-center gap-2">
		<span class="font-medium break-words">{run.target_name}</span>
		<Badge variant={VARIANTS[run.state] ?? 'outline'} data-testid="run-state">{label}</Badge>
		<span class="text-sm text-muted-foreground">{formatWhen(run.started_at)}</span>
	</div>
	<progress
		class="h-2 w-full accent-primary"
		value={done}
		max={Math.max(all, 1)}
		aria-label={m.export_progress_label()}
	></progress>
	<p class="text-sm" data-testid="run-counts">
		{m.export_progress({ done, total: all })}
		{#if countsText(run.counts)}
			<span class="text-muted-foreground">({countsText(run.counts)})</span>
		{/if}
	</p>
	{#if run.error && isOpen(run)}
		<p role="status" class="text-sm text-amber-700 dark:text-amber-400" data-testid="run-waiting">
			{m.export_waiting({ reason: codeText(run.error) })}
		</p>
	{/if}
</div>
