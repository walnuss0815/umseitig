<script lang="ts">
	import { untrack } from 'svelte';
	import { api, type TargetOut } from '#lib/api/client.js';
	import Field from '#lib/components/Field.svelte';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Label } from '#lib/components/ui/label/index.js';
	import { errorText } from '#lib/errors.js';
	import {
		cleanSubfolder,
		DEFAULT_PARALLEL,
		DEFAULT_PATTERN,
		LITERALS,
		MAX_PARALLEL,
		MAX_PATTERN,
		PATTERN_PROBLEMS,
		patternExample,
		patternProblem
	} from '#lib/export/targets.js';
	import { m } from '#lib/paraglide/messages.js';

	// Mounted while open, so every opening starts from the target (or empty).
	let {
		target,
		onclose,
		onsaved
	}: { target?: TargetOut; onclose: () => void; onsaved: () => void } = $props();

	// the form starts from the target as it is when it opens
	const first = untrack(() => target);
	const settings = (first?.settings ?? {}) as Record<string, string | number | undefined>;
	let name = $state(first?.name ?? '');
	let type = $state<string>(first?.type ?? 'folder');
	let subfolder = $state(String(settings.subfolder ?? ''));
	let pattern = $state(String(settings.pattern ?? DEFAULT_PATTERN));
	let url = $state(String(settings.url ?? ''));
	// the server replaces the settings as a whole, so the value is sent every time
	let parallel = $state(String(settings.parallel_exports ?? DEFAULT_PARALLEL));
	// write-only: the server never sends the key back
	let apiKey = $state('');
	let error = $state('');
	let saving = $state(false);

	const problem = $derived(type === 'folder' ? patternProblem(pattern) : null);
	// the subfolder as the server will keep it, or null when it is refused
	const cleaned = $derived(cleanSubfolder(subfolder));
	const subfolderBad = $derived(type === 'folder' && cleaned === null);
	const example = $derived(patternExample(pattern, m.targets_example_album()));
	const typeOptions = $derived([
		{ value: 'folder', label: m.targets_type_folder() },
		{ value: 'immich', label: m.targets_type_immich() }
	]);

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (saving || problem || subfolderBad) return;
		saving = true;
		error = '';
		const body = {
			name,
			settings:
				type === 'folder'
					? { subfolder, pattern, parallel_exports: Number(parallel) }
					: { url: url.trim(), parallel_exports: Number(parallel) },
			// only an Immich target has a key
			...(apiKey && type === 'immich' ? { api_key: apiKey } : {})
		};
		try {
			const { error: failed, response } = target
				? await api.PATCH('/targets/{target_id}', {
						params: { path: { target_id: target.id } },
						body
					})
				: await api.POST('/targets', {
						body: { ...body, type: type as 'folder' | 'immich', enabled: true }
					});
			if (!response.ok) error = errorText(failed, response);
			else onsaved();
		} catch {
			error = m.error_unknown();
		} finally {
			saving = false;
		}
	}
</script>

<Dialog.Root open onOpenChange={(open) => !open && onclose()}>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>{target ? m.targets_edit_title() : m.targets_create_title()}</Dialog.Title>
		</Dialog.Header>
		<form class="grid gap-4" onsubmit={submit}>
			<Field label={m.targets_name()} bind:value={name} required maxlength={100} />
			{#if !target}
				<OptionSelect label={m.targets_type()} options={typeOptions} bind:value={type} />
			{/if}
			{#if type === 'folder'}
				<Field
					label={m.targets_subfolder()}
					bind:value={subfolder}
					hint={m.targets_subfolder_hint()}
					error={subfolderBad ? m.targets_subfolder_relative() : undefined}
					maxlength={200}
					autocomplete="off"
				/>
				<Field
					label={m.targets_pattern()}
					bind:value={pattern}
					hint={m.targets_pattern_hint(LITERALS)}
					error={problem ? PATTERN_PROBLEMS[problem]() : undefined}
					maxlength={MAX_PATTERN}
					autocomplete="off"
					required
				/>
				{#if !problem && !subfolderBad}
					<p class="text-sm" data-testid="pattern-example">
						{m.targets_pattern_example({ example })}
						<br />
						{m.targets_path_example({
							path: `${cleaned ? `${cleaned}/` : ''}${m.targets_example_album()}/${example}`
						})}
					</p>
				{/if}
			{:else}
				<Field
					label={m.targets_url()}
					bind:value={url}
					hint={m.targets_url_hint()}
					type="text"
					inputmode="url"
					pattern="https?://\S+"
					maxlength={500}
					autocomplete="off"
					required
				/>
				<Field
					label={m.targets_key()}
					bind:value={apiKey}
					type="password"
					autocomplete="new-password"
					data-1p-ignore="true"
					data-lpignore="true"
					spellcheck="false"
					maxlength={500}
					required={!target?.has_key}
					hint={target?.has_key ? m.targets_key_saved_hint() : m.targets_key_hint()}
				/>
			{/if}
			<div class="grid gap-2">
				<Label for="parallel-exports">{m.targets_parallel()}</Label>
				<Input
					id="parallel-exports"
					type="number"
					inputmode="numeric"
					min="1"
					max={MAX_PARALLEL}
					step="1"
					required
					bind:value={parallel}
					aria-describedby="parallel-exports-hint"
				/>
				<p id="parallel-exports-hint" class="text-sm text-muted-foreground">
					{m.targets_parallel_hint({ max: MAX_PARALLEL })}
				</p>
			</div>
			{#if error}
				<p role="alert" class="text-sm text-destructive">{error}</p>
			{/if}
			<Dialog.Footer>
				<Button type="button" variant="outline" onclick={onclose}>{m.cancel()}</Button>
				<Button type="submit" disabled={saving || problem !== null || subfolderBad}>
					{m.save()}
				</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
