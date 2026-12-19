<script lang="ts">
	import { resolve } from '$app/paths';
	import { api, type PreflightOut, type RunDetail, type TargetOut } from '#lib/api/client.js';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { errorText } from '#lib/errors.js';
	import { EXPORT_MAX } from '#lib/export/download.js';
	import { m } from '#lib/paraglide/messages.js';
	import { onMount } from 'svelte';

	// Mounted while open, so every opening starts fresh.
	let {
		photoIds,
		albumId,
		albumName,
		isAdmin,
		onclose,
		oncloseautofocus
	}: {
		photoIds: string[];
		// the album page: the photos are filed under this album
		albumId?: string;
		albumName?: string;
		isAdmin: boolean;
		onclose: () => void;
		oncloseautofocus?: (event: Event) => void;
	} = $props();

	let targets = $state<TargetOut[] | null>(null);
	let targetId = $state('');
	let loadError = $state('');
	let preflight = $state<PreflightOut | null>(null);
	let preflightError = $state('');
	let sendAnyway = $state(false);
	let starting = $state(false);
	let error = $state('');
	let started = $state<RunDetail | null>(null);
	let ticket = 0;

	onMount(async () => {
		try {
			const { data, error: failed, response } = await api.GET('/targets');
			if (!data) loadError = errorText(failed, response);
			else {
				targets = data.filter((target) => target.enabled);
				targetId = targets[0]?.id ?? '';
			}
		} catch {
			loadError = m.error_unknown();
		}
	});

	// The counts follow the chosen target: what it already received depends on it.
	$effect(() => {
		const id = targetId;
		if (!id || photoIds.length > EXPORT_MAX) return;
		const mine = ++ticket;
		preflight = null;
		preflightError = '';
		sendAnyway = false;
		void (async () => {
			try {
				const {
					data,
					error: failed,
					response
				} = await api.POST('/exports/preflight', {
					body: { target_id: id, photo_ids: photoIds, album_id: albumId ?? null }
				});
				if (mine !== ticket) return;
				if (data) preflight = data;
				else preflightError = errorText(failed, response);
			} catch {
				if (mine === ticket) preflightError = m.error_unknown();
			}
		})();
	});

	const tooMany = $derived(photoIds.length > EXPORT_MAX);
	const news = $derived(preflight ? preflight.photos - preflight.already_exported : 0);
	const nothingToSend = $derived(preflight !== null && news === 0 && !sendAnyway);
	const targetOptions = $derived(
		(targets ?? []).map((target) => ({
			value: target.id,
			label: `${target.name} (${target.type === 'immich' ? m.targets_type_immich() : m.targets_type_folder()})`
		}))
	);

	async function start(event: SubmitEvent) {
		event.preventDefault();
		if (starting || !preflight || nothingToSend || tooMany) return;
		starting = true;
		error = '';
		try {
			const {
				data,
				error: failed,
				response
			} = await api.POST('/exports', {
				body: {
					target_id: targetId,
					photo_ids: photoIds,
					album_id: albumId ?? null,
					send_anyway: sendAnyway
				}
			});
			if (data) started = data;
			else error = errorText(failed, response);
		} catch {
			error = m.error_unknown();
		} finally {
			starting = false;
		}
	}
</script>

<Dialog.Root open onOpenChange={(open) => !open && onclose()}>
	<Dialog.Content onCloseAutoFocus={oncloseautofocus}>
		<Dialog.Header>
			<Dialog.Title>{m.export_title({ count: photoIds.length })}</Dialog.Title>
			<Dialog.Description>
				{albumName ? m.export_text_album({ album: albumName }) : m.export_text()}
			</Dialog.Description>
		</Dialog.Header>

		{#if started}
			<p role="status" class="text-sm" data-testid="export-started">{m.export_started()}</p>
			<Dialog.Footer>
				<Button variant="outline" onclick={onclose}>{m.close()}</Button>
				<Button href={resolve('/exports/[id]', { id: started.id })} data-testid="export-run-link">
					{m.export_show_run()}
				</Button>
			</Dialog.Footer>
		{:else if loadError}
			<p role="alert" class="text-sm text-destructive">{loadError}</p>
			<Dialog.Footer>
				<Button variant="outline" onclick={onclose}>{m.close()}</Button>
			</Dialog.Footer>
		{:else if targets === null}
			<p role="status" class="text-sm text-muted-foreground">{m.export_loading()}</p>
		{:else if targets.length === 0}
			<p class="text-sm" data-testid="export-no-target">{m.export_no_target()}</p>
			<Dialog.Footer>
				<Button variant="outline" onclick={onclose}>{m.close()}</Button>
				{#if isAdmin}
					<Button href={resolve('/settings/targets')}>{m.export_set_up_target()}</Button>
				{/if}
			</Dialog.Footer>
		{:else}
			<form class="grid gap-4" onsubmit={start}>
				<OptionSelect label={m.export_target()} options={targetOptions} bind:value={targetId} />
				<div role="status" aria-live="polite" class="grid gap-1 text-sm" data-testid="preflight">
					{#if tooMany}
						<p class="text-destructive" data-testid="export-too-many">
							{m.export_too_many({ max: EXPORT_MAX })}
						</p>
					{:else if preflightError}
						<p class="text-destructive">{preflightError}</p>
					{:else if !preflight}
						<p class="text-muted-foreground">{m.export_checking()}</p>
					{:else}
						<p>{m.export_pre_photos({ count: preflight.photos })}</p>
						{#if preflight.undated > 0}
							<p>{m.export_pre_undated({ count: preflight.undated })}</p>
						{/if}
						{#if preflight.already_exported > 0}
							<p>{m.export_pre_already({ count: preflight.already_exported })}</p>
						{/if}
						{#if !albumName}
							<p class="text-muted-foreground">{m.export_pre_folders()}</p>
						{/if}
					{/if}
				</div>
				{#if preflight && preflight.already_exported > 0}
					<label class="flex min-h-11 items-center gap-2 text-sm">
						<input type="checkbox" class="size-5 shrink-0" bind:checked={sendAnyway} />
						{m.export_send_anyway()}
					</label>
				{/if}
				{#if nothingToSend}
					<p class="text-sm text-muted-foreground">{m.export_all_sent()}</p>
				{/if}
				{#if error}
					<p role="alert" class="text-sm text-destructive">{error}</p>
				{/if}
				<Dialog.Footer>
					<Button type="button" variant="outline" onclick={onclose}>{m.cancel()}</Button>
					<Button type="submit" disabled={!preflight || nothingToSend || starting}>
						{m.export_start()}
					</Button>
				</Dialog.Footer>
			</form>
		{/if}
	</Dialog.Content>
</Dialog.Root>
