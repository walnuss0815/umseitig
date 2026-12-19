<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import UploadIcon from '@lucide/svelte/icons/upload';
	import { api, type SessionOut } from '#lib/api/client.js';
	import { toFormData } from '#lib/api/form.js';
	import Field from '#lib/components/Field.svelte';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { errorText } from '#lib/errors.js';
	import { loadPairingMode, savePairingMode, type PairingMode } from '#lib/import/pairingMode.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const NONE = 'none';
	const NEW = 'new';
	const modes = $derived([
		{ value: 'two_page', label: m.import_mode_two_page() },
		{ value: 'scan_order', label: m.import_mode_scan_order() },
		{ value: 'fronts_only', label: m.import_mode_fronts_only() }
	]);
	const albums = $derived([
		{ value: NEW, label: m.import_album_new() },
		{ value: NONE, label: m.upload_album_none() },
		...data.albums.map((album) => ({ value: album.id, label: album.name }))
	]);

	let album = $state(NEW);
	let albumName = $state('');
	let mode = $state<string>(loadPairingMode());
	let files = $state<File[]>([]);
	let dragging = $state(false);
	let error = $state('');
	let busy = $state(false);

	function drop(event: DragEvent) {
		event.preventDefault();
		dragging = false;
		files = Array.from(event.dataTransfer?.files ?? []);
	}

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		busy = true;
		error = '';
		savePairingMode(mode as PairingMode);
		let session: SessionOut | undefined;
		try {
			const result = await api.POST('/uploads', {
				body: {
					'files[]': files as unknown as string[],
					pairing_mode: mode as 'two_page' | 'scan_order' | 'fronts_only',
					...(album === NEW ? { album_name: albumName.trim() } : {}),
					...(album !== NEW && album !== NONE ? { album_id: album } : {})
				},
				bodySerializer: toFormData
			});
			session = result.data;
			if (!session) error = errorText(result.error, result.response);
		} catch {
			error = m.error_unknown();
		} finally {
			busy = false;
		}
		if (!session) return;
		await goto(resolve('/import/sessions/[id]', { id: session.id }));
	}
</script>

<div class="mx-auto grid max-w-2xl gap-6 p-4">
	<div class="grid gap-1">
		<p class="text-sm text-muted-foreground">
			<a href={resolve('/import')} class="underline-offset-4 hover:underline">{m.import_title()}</a>
		</p>
		<h1 class="text-xl font-semibold">{m.upload_title()}</h1>
	</div>

	<Card.Root>
		<Card.Content>
			<form class="grid gap-4" onsubmit={submit}>
				<p class="text-sm text-muted-foreground">{m.upload_intro()}</p>
				<OptionSelect label={m.upload_album()} options={albums} bind:value={album} />
				{#if album === NEW}
					<Field
						label={m.import_album_name()}
						bind:value={albumName}
						required
						maxlength={200}
						autocomplete="off"
					/>
				{/if}
				<OptionSelect label={m.import_mode()} options={modes} bind:value={mode} />
				<label
					data-drop-target
					class="grid min-h-32 cursor-pointer place-items-center gap-2 rounded-lg border-2 border-dashed p-4 text-center focus-within:ring-3 focus-within:ring-ring/50 {dragging
						? 'border-primary bg-muted'
						: ''}"
					ondragover={(event) => {
						event.preventDefault();
						dragging = true;
					}}
					ondragleave={() => (dragging = false)}
					ondrop={drop}
				>
					<UploadIcon class="size-6" aria-hidden="true" />
					<span class="font-medium">{m.upload_choose()}</span>
					<span class="text-sm text-muted-foreground">{m.upload_hint()}</span>
					<input
						type="file"
						multiple
						accept="image/*,application/pdf"
						class="sr-only"
						onchange={(event) => (files = Array.from(event.currentTarget.files ?? []))}
					/>
				</label>
				{#if files.length > 0}
					<div class="grid gap-1 text-sm">
						<p class="font-medium">{m.upload_selected({ count: files.length })}</p>
						<ul class="list-inside list-disc break-words text-muted-foreground">
							{#each files as file, index (index)}
								<li>{file.name}</li>
							{/each}
						</ul>
					</div>
				{/if}
				{#if error}
					<p role="alert" class="text-sm text-destructive">{error}</p>
				{/if}
				<Button type="submit" class="h-11" disabled={busy || files.length === 0}>
					{busy ? m.upload_busy() : m.upload_submit()}
				</Button>
			</form>
		</Card.Content>
	</Card.Root>
</div>
