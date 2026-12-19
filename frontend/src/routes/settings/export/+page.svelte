<script lang="ts">
	import { resolve } from '$app/paths';
	import { untrack } from 'svelte';
	import { api } from '#lib/api/client.js';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { Label } from '#lib/components/ui/label/index.js';
	import { Textarea } from '#lib/components/ui/textarea/index.js';
	import { errorText } from '#lib/errors.js';
	import {
		DEFAULT_TEMPLATE,
		PLACEHOLDER_TEXTS,
		unknownPlaceholderText
	} from '#lib/export/template.js';
	import { languageOptions } from '#lib/i18n.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const saved = untrack(() => data.settings);
	let language = $state<string>(saved?.content_language ?? 'de');
	let template = $state(saved?.template ?? DEFAULT_TEMPLATE);
	let saving = $state(false);
	let status = $state('');
	let error = $state('');
	// `note`: nothing to show yet, which is no error
	let preview = $state<{ text: string } | { error: string } | { note: string } | null>(null);
	const templateId = $props.id();

	// The preview follows the typing, a moment after the last key; an answer to an older text is dropped.
	let ticket = 0;
	async function show(text: string, mine: number) {
		try {
			const {
				data: shown,
				error: failed,
				response
			} = await api.POST('/export/template/preview', {
				body: { template: text }
			});
			if (mine !== ticket) return;
			if (shown) preview = { text: shown.description };
			// the preview needs a photo to show the description of
			else if (response.status === 404) preview = { note: m.export_preview_no_photo() };
			else preview = { error: refusal(failed, response) };
		} catch {
			if (mine === ticket) preview = { error: m.error_unknown() };
		}
	}
	$effect(() => {
		const text = template;
		const mine = ++ticket;
		const timer = setTimeout(() => void show(text, mine), 300);
		return () => clearTimeout(timer);
	});

	function refusal(failed: unknown, response: Response): string {
		return unknownPlaceholderText(failed) ?? errorText(failed, response);
	}

	async function save(event: SubmitEvent) {
		event.preventDefault();
		if (saving) return;
		saving = true;
		status = error = '';
		try {
			const { error: failed, response } = await api.PUT('/settings/export', {
				body: { content_language: language as 'de' | 'en', template }
			});
			if (!response.ok) error = refusal(failed, response);
			else status = m.saved();
		} catch {
			error = m.error_unknown();
		} finally {
			saving = false;
		}
	}
</script>

<div class="mx-auto grid max-w-2xl gap-4 p-4">
	<div class="grid gap-1">
		<p class="text-sm text-muted-foreground">
			<a href={resolve('/settings')} class="underline-offset-4 hover:underline">
				{m.settings_title()}
			</a>
		</p>
		<h1 class="text-xl font-semibold">{m.export_settings_title()}</h1>
	</div>

	{#if !data.settings}
		<p role="alert" class="text-sm text-destructive">{m.export_settings_load_failed()}</p>
	{:else}
		<form class="grid gap-4" onsubmit={save}>
			<Card.Root>
				<Card.Header><Card.Title><h2>{m.export_language_title()}</h2></Card.Title></Card.Header>
				<Card.Content class="grid gap-2">
					<OptionSelect
						label={m.export_language()}
						options={languageOptions()}
						bind:value={language}
					/>
					<p class="text-sm text-muted-foreground">{m.export_language_hint()}</p>
				</Card.Content>
			</Card.Root>

			<Card.Root>
				<Card.Header><Card.Title><h2>{m.export_template_title()}</h2></Card.Title></Card.Header>
				<Card.Content class="grid gap-4">
					<div class="grid gap-2">
						<Label for={templateId}>{m.export_template()}</Label>
						<Textarea
							id={templateId}
							bind:value={template}
							rows={6}
							maxlength={2000}
							class="font-mono"
							aria-describedby="template-hint"
						/>
						<p id="template-hint" class="text-sm text-muted-foreground">
							{m.export_template_hint()}
						</p>
					</div>
					<dl class="grid gap-1 text-sm" aria-label={m.export_placeholders()}>
						{#each PLACEHOLDER_TEXTS as placeholder (placeholder.name)}
							<div class="grid gap-x-3 sm:grid-cols-[10rem_1fr]">
								<dt class="font-mono">{`{${placeholder.name}}`}</dt>
								<dd class="text-muted-foreground">{placeholder.text()}</dd>
							</div>
						{/each}
					</dl>
					<div class="grid gap-2">
						<h3 class="text-sm font-medium">{m.export_preview()}</h3>
						<!-- no live region: the text changes with every key; only an error is announced -->
						<div
							class="min-h-16 rounded-lg border bg-muted/30 p-3 text-sm"
							data-testid="template-preview"
						>
							{#if !preview}
								<span class="text-muted-foreground">{m.export_preview_loading()}</span>
							{:else if 'error' in preview}
								<span role="alert" class="text-destructive">{preview.error}</span>
							{:else if 'note' in preview}
								<span class="text-muted-foreground">{preview.note}</span>
							{:else if preview.text === ''}
								<span class="text-muted-foreground">{m.export_preview_empty()}</span>
							{:else}
								<pre class="font-sans break-words whitespace-pre-wrap">{preview.text}</pre>
							{/if}
						</div>
						<p class="text-sm text-muted-foreground">{m.export_preview_hint()}</p>
					</div>
				</Card.Content>
			</Card.Root>

			{#if error}
				<p role="alert" class="text-sm text-destructive">{error}</p>
			{/if}
			{#if status}
				<p role="status" class="text-sm">{status}</p>
			{/if}
			<div class="flex flex-wrap gap-2">
				<Button type="submit" disabled={saving}>{m.save()}</Button>
				<Button type="button" variant="outline" onclick={() => (template = DEFAULT_TEMPLATE)}>
					{m.export_template_reset()}
				</Button>
			</div>
		</form>
	{/if}
</div>
