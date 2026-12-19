<script lang="ts">
	import { api, type ParsedDate } from '#lib/api/client.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Label } from '#lib/components/ui/label/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import { describeDate, formatDate, isoDay } from '#lib/photo/dates.js';

	let {
		value = $bindable(),
		albumId,
		stored,
		readonly = false,
		rejected = $bindable(false)
	}: {
		value: string;
		albumId: string | null;
		// the reading saved with the photo, shown while the text is the saved one
		stored: ParsedDate | null;
		readonly?: boolean;
		rejected?: boolean;
	} = $props();

	const id = $props.id();

	// The server's reading of the text typed; `for` is the text it answers, so an old answer is
	// never shown for newer text.
	let parsed = $state<{ for: string; result: ParsedDate } | null>(null);

	const savedText = $derived(stored?.text.trim() ?? null);

	$effect(() => {
		const text = value.trim();
		const album = albumId;
		if (!text || text === savedText) return;
		const controller = new AbortController();
		const timer = setTimeout(() => void ask(), 300);
		async function ask() {
			try {
				const { data } = await api.POST('/dates/parse', {
					body: { text, album_id: album },
					signal: controller.signal
				});
				if (data && !controller.signal.aborted) parsed = { for: text, result: data };
			} catch {
				// the hint is a convenience; saving still checks the text
			}
		}
		return () => {
			clearTimeout(timer);
			controller.abort();
		};
	});

	const result = $derived(
		stored && value.trim() !== '' && value.trim() === savedText
			? stored
			: parsed && parsed.for === value.trim()
				? parsed.result
				: null
	);
	const error = $derived(result?.error ?? null);
	const refused = $derived(
		error === 'invalid_date' || error === 'future' || error === 'unrecognised'
	);
	$effect(() => {
		rejected = refused;
	});

	const errorMessage = $derived(
		{
			invalid_date: m.error_invalid_date(),
			future: m.error_future(),
			unrecognised: m.error_unrecognised(),
			no_year: m.error_no_year()
		}[error ?? 'no_year']
	);
</script>

<div class="grid gap-2">
	<Label for={id}>{m.photopage_field_date()}</Label>
	<Input
		{id}
		bind:value
		{readonly}
		aria-invalid={refused}
		aria-describedby="{id}-hint"
		placeholder={m.photopage_date_placeholder()}
	/>
	<div id="{id}-hint" class="grid gap-2 text-sm" aria-live="polite" data-testid="date-hint">
		{#if result && !error}
			<p class="text-muted-foreground">{describeDate(result)}</p>
		{:else if result && error === 'no_year'}
			<p class="text-muted-foreground">{errorMessage}</p>
			{#if result.suggestion && !readonly}
				{@const suggestion = result.suggestion}
				<div>
					<Button variant="outline" onclick={() => (value = isoDay(suggestion))}>
						{m.photopage_date_use({ date: formatDate(suggestion, 'day') })}
					</Button>
				</div>
			{/if}
		{:else if result && error}
			<p class="text-destructive">{errorMessage}</p>
		{/if}
	</div>
</div>
