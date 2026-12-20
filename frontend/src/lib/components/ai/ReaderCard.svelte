<script lang="ts">
	import { untrack } from 'svelte';
	import { api, type ReaderIn, type ReaderOut } from '#lib/api/client.js';
	import { percent, stateText, timeText, type ReaderStatus } from '#lib/ai/status.js';
	import Field from '#lib/components/Field.svelte';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';

	let {
		reader,
		status,
		onupdate
	}: {
		reader: ReaderOut;
		status: ReaderStatus | undefined;
		onupdate: (reader: ReaderOut) => void;
	} = $props();

	const slot = untrack(() => reader.slot);
	const number = slot === 'reader_2' ? 2 : 1;

	let url = $state(untrack(() => reader.url));
	let model = $state(untrack(() => reader.model));
	let key = $state('');
	let removeKey = $state(false);
	let confirmed = $state(untrack(() => reader.external_confirmed));
	// the ids the server offers: after a save, or from the refusal of a name it does not offer
	let offered = $state<string[]>(untrack(() => reader.models ?? []));
	let cloud = $state<string[]>(untrack(() => reader.cloud_models));
	let needConfirm = $state(false);
	let busy = $state(false);
	let message = $state('');
	let problem = $state('');
	let visionAnswer = $state<string | null>(null);

	const dirty = $derived(
		url.trim() !== reader.url ||
			model !== reader.model ||
			key !== '' ||
			removeKey ||
			(confirmed !== reader.external_confirmed && (reader.external || needConfirm))
	);
	const options = $derived(
		[...new Set([...offered, ...(model ? [model] : [])])].map((id) => ({ value: id, label: id }))
	);
	const percentText = $derived(percent(status?.progress));

	async function put(body: ReaderIn) {
		busy = true;
		message = problem = '';
		try {
			const { data, error, response } = await api.PUT('/ai/readers/{slot}', {
				params: { path: { slot } },
				body
			});
			if (data) {
				onupdate(data);
				offered = data.models ?? [];
				cloud = data.cloud_models;
				return data;
			}
			const detail = (error as { detail?: string; models?: string[] } | undefined) ?? {};
			if (detail.detail === 'model_not_offered') offered = detail.models ?? [];
			if (detail.detail === 'external_confirmation_required') needConfirm = true;
			problem = errorText(error, response);
		} catch {
			problem = m.error_unknown();
		} finally {
			busy = false;
		}
		return null;
	}

	async function save() {
		const body: ReaderIn = { url: url.trim(), model };
		if (removeKey) body.api_key = '';
		else if (key !== '') body.api_key = key;
		if (reader.external || needConfirm) body.external_confirmed = confirmed;
		// a changed reader has to pass the vision check again before it reads
		if (url.trim() !== reader.url || model !== reader.model || key !== '' || removeKey) {
			body.enabled = false;
		}
		const saved = await put(body);
		if (saved) {
			key = '';
			removeKey = false;
			message = m.ai_reader_saved();
			visionAnswer = null;
		}
	}

	async function setEnabled(enabled: boolean) {
		const saved = await put({ enabled });
		if (saved) message = enabled ? m.ai_reader_enabled() : m.ai_reader_disabled();
	}

	async function check() {
		busy = true;
		message = problem = '';
		visionAnswer = null;
		try {
			const { data, error, response } = await api.POST('/ai/readers/{slot}/vision-check', {
				params: { path: { slot } }
			});
			if (!data) {
				problem = errorText(error, response);
				return;
			}
			const result = data as { ok: boolean; answer: string; stored: boolean };
			if (result.ok) message = m.ai_vision_ok();
			else {
				problem = m.ai_vision_failed();
				visionAnswer = result.answer;
			}
			const { data: fresh } = await api.GET('/ai/readers/{slot}', { params: { path: { slot } } });
			if (fresh) onupdate(fresh);
		} catch {
			problem = m.error_unknown();
		} finally {
			busy = false;
		}
	}
</script>

<Card.Root data-testid="reader-{number}">
	<Card.Header>
		<Card.Title><h2>{m.ai_reader_title({ number })}</h2></Card.Title>
	</Card.Header>
	<Card.Content class="grid gap-4">
		{#if reader.from_config}
			<p class="text-sm text-muted-foreground" data-testid="from-config">
				{m.ai_reader_from_config()}
			</p>
		{/if}

		<form
			class="grid gap-4"
			onsubmit={(event) => {
				event.preventDefault();
				void save();
			}}
		>
			<Field
				label={m.ai_reader_url()}
				hint={m.ai_reader_url_hint()}
				bind:value={url}
				inputmode="url"
				autocomplete="off"
				placeholder="http://models:8080/v1"
			/>
			{#if options.length > 0}
				<OptionSelect label={m.ai_reader_model()} {options} bind:value={model} />
			{:else}
				<Field label={m.ai_reader_model()} hint={m.ai_reader_model_hint()} bind:value={model} />
			{/if}
			<Field
				label={m.ai_reader_key()}
				hint={reader.has_key && !removeKey ? m.ai_reader_key_stored() : m.ai_reader_key_none()}
				type="password"
				autocomplete="off"
				bind:value={key}
			/>
			{#if reader.has_key}
				<label class="flex min-h-11 items-center gap-2 text-sm">
					<input type="checkbox" class="size-5 shrink-0" bind:checked={removeKey} />
					{m.ai_reader_key_remove()}
				</label>
			{/if}

			{#if reader.external || needConfirm}
				<div
					class="grid gap-2 rounded-lg border border-amber-500 p-3 text-sm"
					data-testid="external"
				>
					<p class="font-medium">{m.ai_external_title()}</p>
					<p>{m.ai_external_text()}</p>
					<label class="flex min-h-11 items-center gap-2">
						<input type="checkbox" class="size-5 shrink-0" bind:checked={confirmed} />
						{m.ai_external_confirm()}
					</label>
				</div>
			{/if}

			{#if cloud.length > 0}
				<div class="grid gap-1 rounded-lg border border-amber-500 p-3 text-sm" data-testid="cloud">
					<p class="font-medium">{m.ai_cloud_title()}</p>
					<p>{m.ai_cloud_text()}</p>
					<ul class="list-disc pl-5 break-all">
						{#each cloud as id (id)}
							<li>{id}</li>
						{/each}
					</ul>
				</div>
			{/if}

			<div class="flex flex-wrap gap-2">
				<Button type="submit" disabled={busy || !dirty || !url.trim() || !model.trim()}>
					{m.save()}
				</Button>
				<Button
					variant="outline"
					disabled={busy || dirty || !reader.configured}
					onclick={check}
					data-testid="vision-check"
				>
					{m.ai_vision_check()}
				</Button>
				{#if reader.enabled}
					<Button
						variant="outline"
						disabled={busy}
						onclick={() => setEnabled(false)}
						data-testid="disable"
					>
						{m.ai_reader_disable()}
					</Button>
				{:else}
					<Button
						variant="outline"
						disabled={busy || dirty || !reader.configured || !reader.vision_ok}
						onclick={() => setEnabled(true)}
						data-testid="enable"
					>
						{m.ai_reader_enable()}
					</Button>
				{/if}
			</div>
			{#if reader.configured && !reader.enabled && !reader.vision_ok}
				<p class="text-sm text-muted-foreground">{m.ai_vision_needed()}</p>
			{/if}
			{#if problem}
				<p role="alert" class="text-sm text-destructive" data-testid="reader-problem">{problem}</p>
			{/if}
			{#if visionAnswer !== null}
				<p class="text-sm break-words text-muted-foreground">
					{m.ai_vision_answer({ answer: visionAnswer })}
				</p>
			{/if}
			{#if message}
				<p role="status" class="text-sm" data-testid="reader-message">{message}</p>
			{/if}
		</form>

		<div class="grid gap-1 border-t pt-3 text-sm" data-testid="reader-status" aria-live="polite">
			<p>
				<span class="font-medium">{m.ai_status()}:</span>
				{stateText(status?.state ?? 'off')}
				{#if reader.enabled}· {m.ai_reader_enabled_state()}{/if}
			</p>
			{#if percentText !== null && (status?.state === 'downloading' || status?.state === 'loading')}
				<progress
					class="w-full"
					max="100"
					value={percentText}
					aria-label={stateText(status.state)}
					data-testid="reader-progress"
				></progress>
				<p class="text-muted-foreground">{percentText} %</p>
			{/if}
			{#if status?.waiting && status.next_try_at}
				<p class="text-muted-foreground">{m.ai_waiting({ time: timeText(status.next_try_at) })}</p>
			{/if}
			{#if status?.last_error}
				<p class="break-words text-destructive" data-testid="reader-error">
					{m.ai_last_error({ error: status.last_error })}
				</p>
			{/if}
		</div>
	</Card.Content>
</Card.Root>
