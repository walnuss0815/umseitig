<script lang="ts">
	import { Combobox } from 'bits-ui';
	import { tick, untrack } from 'svelte';
	import CheckIcon from '@lucide/svelte/icons/check';
	import XIcon from '@lucide/svelte/icons/x';
	import { filterAlbums, recentAlbums } from '#lib/albums/recent.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Label } from '#lib/components/ui/label/index.js';
	import { m } from '#lib/paraglide/messages.js';

	let {
		albums,
		value = $bindable(),
		userId,
		label
	}: {
		albums: { id: string; name: string }[];
		value: string[];
		userId: string;
		label: string;
	} = $props();

	const id = $props.id();
	// read once: the picker lives as long as one photo page
	const recent = untrack(() => recentAlbums(userId));

	let query = $state('');
	let open = $state(false);
	let chips = $state<HTMLElement | null>(null);

	// The chip that goes takes its remove button along: the focus moves to the next chip's, or to the
	// input when there is none.
	async function remove(albumId: string) {
		const at = value.indexOf(albumId);
		value = value.filter((other) => other !== albumId);
		await tick();
		const buttons = chips?.querySelectorAll<HTMLElement>('button') ?? [];
		(buttons[at] ?? document.getElementById(id))?.focus();
	}

	const names = $derived(new Map(albums.map((album) => [album.id, album.name])));
	const found = $derived(filterAlbums(albums, query, recent));
	// under a heading only while nothing is typed
	const recentFound = $derived(
		query.trim() ? [] : found.filter((album) => recent.includes(album.id))
	);
	const others = $derived(found.filter((album) => !recentFound.includes(album)));
</script>

{#snippet item(album: { id: string; name: string })}
	<Combobox.Item
		value={album.id}
		label={album.name}
		class="flex min-h-11 w-full cursor-default items-center gap-2 rounded-md py-1 pr-2 pl-2 text-sm outline-hidden select-none data-highlighted:bg-accent data-highlighted:text-accent-foreground md:min-h-8"
	>
		{#snippet children({ selected })}
			<span class="min-w-0 flex-1 break-words">{album.name}</span>
			{#if selected}<CheckIcon class="size-4 shrink-0" aria-hidden="true" />{/if}
		{/snippet}
	</Combobox.Item>
{/snippet}

<div class="grid gap-2">
	<Label for={id}>{label}</Label>
	{#if value.length > 0}
		<ul class="flex flex-wrap gap-2" aria-label={label} bind:this={chips}>
			{#each value as albumId (albumId)}
				{@const name = names.get(albumId) ?? albumId}
				<li
					data-testid="album-chip"
					class="inline-flex min-h-8 max-w-full items-center rounded-full border bg-secondary pl-3 text-sm text-secondary-foreground"
				>
					<span class="min-w-0 break-words">{name}</span>
					<button
						type="button"
						class="grid size-11 shrink-0 place-items-center rounded-full focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none md:size-8"
						aria-label={m.albums_remove({ name })}
						onclick={() => remove(albumId)}
					>
						<XIcon class="size-4" aria-hidden="true" />
					</button>
				</li>
			{/each}
		</ul>
	{/if}
	<Combobox.Root type="multiple" bind:value bind:open onValueChange={() => (query = '')}>
		<Combobox.Input {id} autocomplete="off" placeholder={m.albums_search()}>
			{#snippet child({ props })}
				<Input
					{...props}
					value={query}
					oninput={(event: Event & { currentTarget: HTMLInputElement }) => {
						(props as { oninput: (event: Event) => void }).oninput(event);
						query = event.currentTarget.value;
						open = true;
					}}
					onfocus={() => (open = true)}
				/>
			{/snippet}
		</Combobox.Input>
		<Combobox.Portal>
			<Combobox.Content
				sideOffset={4}
				class="z-50 max-h-72 w-(--bits-combobox-anchor-width) min-w-36 overflow-y-auto rounded-lg bg-popover p-1 text-popover-foreground shadow-md ring-1 ring-foreground/10"
			>
				<Combobox.Viewport>
					{#if recentFound.length > 0}
						<Combobox.Group>
							<Combobox.GroupHeading class="px-2 py-1.5 text-xs text-muted-foreground">
								{m.albums_recent()}
							</Combobox.GroupHeading>
							{#each recentFound as album (album.id)}{@render item(album)}{/each}
						</Combobox.Group>
					{/if}
					{#each others as album (album.id)}{@render item(album)}{/each}
					{#if found.length === 0}
						<p class="px-2 py-3 text-sm text-muted-foreground">
							{albums.length === 0 ? m.photopage_albums_none() : m.albums_no_match()}
						</p>
					{/if}
				</Combobox.Viewport>
			</Combobox.Content>
		</Combobox.Portal>
	</Combobox.Root>
</div>
