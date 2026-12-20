<script lang="ts">
	import { resolve } from '$app/paths';
	import type { PhotoOut } from '#lib/api/client.js';
	import QualityBars from '#lib/components/photo/QualityBars.svelte';
	import { dateText, placeText } from '#lib/duplicates/merge.js';
	import { m } from '#lib/paraglide/messages.js';
	import Thumb from '#lib/components/Thumb.svelte';

	let {
		photo,
		name,
		side,
		kept,
		suggested,
		onpick
	}: {
		photo: PhotoOut;
		// "Left photo" / "Right photo"
		name: string;
		side: 'a' | 'b';
		kept: boolean;
		suggested: boolean;
		onpick: () => void;
	} = $props();

	const none = $derived(m.photopage_none());
	const rows = $derived([
		{ key: 'date', label: m.photopage_field_date(), text: dateText(photo) },
		{ key: 'place', label: m.photopage_field_place(), text: placeText(photo) },
		{ key: 'caption', label: m.photopage_field_caption(), text: photo.caption ?? '' },
		{
			key: 'own_description',
			label: m.photopage_field_own_description(),
			text: photo.own_description ?? ''
		},
		{ key: 'back_text', label: m.photopage_field_back_text(), text: photo.back_text ?? '' },
		{ key: 'back_names', label: m.photopage_field_back_names(), text: photo.back_names ?? '' },
		{
			key: 'tags',
			label: m.photopage_field_tags(),
			text: photo.tags.map((t) => t.name).join(', ')
		},
		{
			key: 'albums',
			label: m.photopage_field_albums(),
			text: photo.albums.map((a) => a.name).join(', ')
		}
	]);
</script>

<section
	aria-labelledby="pair-{side}-name"
	data-testid="pair-{side}"
	data-photo={photo.id}
	data-kept={kept}
	class="grid min-w-0 content-start gap-3 rounded-lg border p-2 sm:p-3 {kept
		? 'border-primary ring-2 ring-primary'
		: ''}"
>
	<div class="grid gap-1">
		<h2 id="pair-{side}-name" class="text-sm font-semibold sm:text-base">{name}</h2>
		{#if suggested}
			<p class="text-xs font-medium text-primary" data-testid="suggested">
				{m.duplicates_suggested()}
			</p>
		{/if}
	</div>

	{#if photo.front}
		<Thumb
			sideId={photo.front.id}
			editVersion={photo.front.edit_version}
			alt={m.duplicates_front_alt({ side: name })}
			class="aspect-square"
		/>
	{/if}
	{#if photo.back}
		<div class="grid gap-1">
			<p class="text-xs text-muted-foreground">{m.duplicates_back()}</p>
			<Thumb
				sideId={photo.back.id}
				editVersion={photo.back.edit_version}
				alt={m.duplicates_back_alt({ side: name })}
				class="h-20 w-full"
			/>
		</div>
	{:else}
		<p class="text-xs text-muted-foreground" data-testid="no-back">{m.duplicates_no_back()}</p>
	{/if}

	<dl class="grid gap-1.5 text-xs sm:text-sm">
		{#each rows as row (row.key)}
			<div class="min-w-0">
				<dt class="text-muted-foreground">{row.label}</dt>
				<dd class="break-words whitespace-pre-wrap" data-testid="pair-{side}-{row.key}">
					{row.text || none}
				</dd>
			</div>
		{/each}
	</dl>

	{#if photo.quality}
		<QualityBars quality={photo.quality} />
	{/if}

	<a
		href={resolve('/photos/[id]', { id: photo.id })}
		class="rounded-md text-sm underline focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
	>
		{m.duplicates_open_photo()}
	</a>

	<label class="flex min-h-11 items-center gap-2 text-sm font-medium">
		<input
			type="radio"
			id="keep-{side}"
			name="keep"
			class="size-5 shrink-0"
			value={side}
			checked={kept}
			onchange={onpick}
		/>
		{m.duplicates_keep()}<span class="sr-only"> ({name})</span>
	</label>
</section>
