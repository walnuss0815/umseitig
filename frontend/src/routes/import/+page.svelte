<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import TriangleAlertIcon from '@lucide/svelte/icons/triangle-alert';
	import { api } from '#lib/api/client.js';
	import Field from '#lib/components/Field.svelte';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { errorText } from '#lib/errors.js';
	import { sessionStateText } from '#lib/import/labels.js';
	import {
		loadPairingMode,
		modeOptions,
		savePairingMode,
		type PairingMode
	} from '#lib/import/pairingMode.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const NEW = 'new';
	const hints: Record<PairingMode, () => string> = {
		two_page: m.import_mode_two_page_hint,
		scan_order: m.import_mode_scan_order_hint,
		fronts_only: m.import_mode_fronts_only_hint
	};
	const modes = $derived(modeOptions().map((mode) => ({ ...mode, hint: hints[mode.value]() })));
	const albums = $derived([
		{ value: NEW, label: m.import_album_new() },
		...data.albums.map((album) => ({ value: album.id, label: album.name }))
	]);

	let album = $state(NEW);
	let albumName = $state('');
	let mode = $state<string>(loadPairingMode());
	let envelope = $state(false);
	let error = $state('');
	let busy = $state(false);

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		busy = true;
		error = '';
		savePairingMode(mode as PairingMode);
		try {
			const {
				data: session,
				error: err,
				response
			} = await api.POST('/sessions', {
				body: {
					...(album === NEW ? { album_name: albumName.trim() } : { album_id: album }),
					pairing_mode: mode as PairingMode,
					expects_envelope: envelope
				}
			});
			if (!session) {
				error = errorText(err, response);
				return;
			}
			await goto(resolve('/import/sessions/[id]', { id: session.id }));
		} catch {
			error = m.error_unknown();
		} finally {
			busy = false;
		}
	}
</script>

<div class="mx-auto grid max-w-2xl gap-6 p-4">
	<h1 class="text-xl font-semibold">{m.import_title()}</h1>

	{#if data.folderErrors.length > 0}
		<div role="alert" class="grid gap-1 rounded-lg border border-destructive p-3 text-sm">
			<p class="flex items-center gap-2 font-medium text-destructive">
				<TriangleAlertIcon class="size-4" aria-hidden="true" />
				{m.import_folder_errors()}
			</p>
			<ul class="list-inside list-disc break-words">
				{#each data.folderErrors as { folder, text } (folder)}
					<li>{folder}: {text}</li>
				{/each}
			</ul>
		</div>
	{/if}

	<Card.Root>
		<Card.Header>
			<Card.Title><h2>{m.import_start()}</h2></Card.Title>
			<Card.Description>{m.import_start_intro()}</Card.Description>
		</Card.Header>
		<Card.Content>
			<form class="grid gap-4" onsubmit={submit}>
				<OptionSelect label={m.import_album_existing()} options={albums} bind:value={album} />
				{#if album === NEW}
					<Field
						label={m.import_album_name()}
						bind:value={albumName}
						required
						pattern=".*\S.*"
						maxlength={200}
						autocomplete="off"
					/>
				{/if}
				<div class="grid gap-2">
					<OptionSelect label={m.import_mode()} options={modes} bind:value={mode} />
					<p class="text-sm text-muted-foreground">
						{modes.find((option) => option.value === mode)?.hint}
					</p>
				</div>
				<div class="flex items-start gap-3">
					<input
						id="envelope"
						type="checkbox"
						bind:checked={envelope}
						aria-describedby="envelope-hint"
						class="mt-3.5 size-4"
					/>
					<div class="grid gap-1">
						<label for="envelope" class="flex min-h-11 items-center text-sm font-medium">
							{m.import_envelope()}
						</label>
						<p id="envelope-hint" class="text-sm text-muted-foreground">
							{m.import_envelope_hint()}
						</p>
					</div>
				</div>
				{#if error}
					<p role="alert" class="text-sm text-destructive">{error}</p>
				{/if}
				<Button type="submit" disabled={busy}>{m.import_start()}</Button>
			</form>
		</Card.Content>
	</Card.Root>

	<section class="grid gap-2" aria-labelledby="open-sessions">
		<h2 id="open-sessions" class="text-lg font-semibold">{m.import_open_sessions()}</h2>
		{#if data.sessions.length === 0}
			<p class="text-sm text-muted-foreground">{m.import_open_none()}</p>
		{:else}
			<ul class="grid gap-2">
				{#each data.sessions as session (session.id)}
					<li>
						<a
							href={resolve('/import/sessions/[id]', { id: session.id })}
							class="grid gap-1 rounded-lg border p-3 hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
						>
							<span class="font-medium break-words">
								{session.album?.name ?? m.upload_album_none()}
							</span>
							<span class="text-sm text-muted-foreground">
								{session.owner.display_name} · {sessionStateText(session.state)}
							</span>
						</a>
					</li>
				{/each}
			</ul>
		{/if}
	</section>

	<div class="flex flex-wrap gap-2">
		<Button variant="outline" href={resolve('/import/check')}>
			{m.import_check_link()}
		</Button>
		<Button variant="outline" href={resolve('/import/upload')}>
			{m.import_upload_link()}
		</Button>
	</div>
</div>
