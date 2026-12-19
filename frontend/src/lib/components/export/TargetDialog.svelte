<script lang="ts">
	import { untrack } from 'svelte';
	import { api, type TargetOut } from '#lib/api/client.js';
	import Field from '#lib/components/Field.svelte';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { errorText } from '#lib/errors.js';
	import {
		DEFAULT_PATTERN,
		LITERALS,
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
	const settings = (first?.settings ?? {}) as Record<string, string | undefined>;
	let name = $state(first?.name ?? '');
	let type = $state<string>(first?.type ?? 'folder');
	let subfolder = $state(settings.subfolder ?? '');
	let pattern = $state(settings.pattern ?? DEFAULT_PATTERN);
	let url = $state(settings.url ?? '');
	// write-only: the server never sends the key back
	let apiKey = $state('');
	let error = $state('');
	let saving = $state(false);

	const problem = $derived(type === 'folder' ? patternProblem(pattern) : null);
	const typeOptions = $derived([
		{ value: 'folder', label: m.targets_type_folder() },
		{ value: 'immich', label: m.targets_type_immich() }
	]);

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (saving || problem) return;
		saving = true;
		error = '';
		const body = {
			name,
			settings: type === 'folder' ? { subfolder, pattern } : { url: url.trim() },
			...(apiKey ? { api_key: apiKey } : {})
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
					maxlength={200}
					autocomplete="off"
				/>
				<Field
					label={m.targets_pattern()}
					bind:value={pattern}
					hint={m.targets_pattern_hint(LITERALS)}
					maxlength={MAX_PATTERN}
					autocomplete="off"
					required
					aria-invalid={problem ? true : undefined}
				/>
				<p role="status" class="text-sm" data-testid="pattern-example">
					{#if problem}
						<span class="text-destructive">{PATTERN_PROBLEMS[problem]()}</span>
					{:else}
						{m.targets_pattern_example({
							example: patternExample(pattern, m.targets_example_album())
						})}
					{/if}
				</p>
			{:else}
				<Field
					label={m.targets_url()}
					bind:value={url}
					hint={m.targets_url_hint()}
					type="text"
					inputmode="url"
					maxlength={500}
					autocomplete="off"
					required
				/>
				<Field
					label={m.targets_key()}
					bind:value={apiKey}
					type="password"
					autocomplete="off"
					maxlength={500}
					required={!target?.has_key}
					hint={target?.has_key ? m.targets_key_saved_hint() : m.targets_key_hint()}
				/>
			{/if}
			{#if error}
				<p role="alert" class="text-sm text-destructive">{error}</p>
			{/if}
			<Dialog.Footer>
				<Button type="button" variant="outline" onclick={onclose}>{m.cancel()}</Button>
				<Button type="submit" disabled={saving || problem !== null}>{m.save()}</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
