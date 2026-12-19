<script lang="ts">
	import XIcon from '@lucide/svelte/icons/x';
	import {
		api,
		type AlbumOut,
		type BulkSet,
		type ParsedDate,
		type TagOut
	} from '#lib/api/client.js';
	import Field from '#lib/components/Field.svelte';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Label } from '#lib/components/ui/label/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import { dateErrorText, formatDate } from '#lib/photos/dates.js';
	import type { PhotoBulk } from '#lib/photos/bulk.svelte.js';
	import { addName, parseCoordinate, placeProblem, type BulkKind } from '#lib/photos/fields.js';

	// Mounted while open, so every opening starts with an empty form.
	let {
		kind,
		count,
		bulk,
		albums,
		tags,
		onclose,
		oncloseautofocus
	}: {
		kind: BulkKind;
		count: number;
		bulk: PhotoBulk;
		albums: AlbumOut[];
		tags: TagOut[];
		onclose: () => void;
		oncloseautofocus: (event: Event) => void;
	} = $props();

	const id = $props.id();
	const TITLES: Record<BulkKind, (params: { count: number }) => string> = {
		date: m.bulk_date_title,
		place: m.bulk_place_title,
		tags_add: m.bulk_tags_add_title,
		tags_remove: m.bulk_tags_remove_title,
		album_add: m.bulk_album_add_title,
		album_remove: m.bulk_album_remove_title
	};

	let error = $state('');

	let dateText = $state('');
	let parsed = $state<ParsedDate | null>(null);
	let checking = $state(false);
	// The server reads the date; it is the one source of truth for what a text means.
	$effect(() => {
		const text = dateText.trim();
		parsed = null;
		checking = text !== '';
		if (!text || kind !== 'date') return;
		let current = true;
		async function parse() {
			try {
				const { data } = await api.POST('/dates/parse', {
					body: { text, album_id: null }
				});
				if (current) parsed = data ?? null;
			} catch {
				// the hint stays empty; saving asks the server again
			}
			if (current) checking = false;
		}
		const timer = setTimeout(() => void parse(), 300);
		return () => {
			current = false;
			clearTimeout(timer);
		};
	});

	let placeName = $state('');
	let latitude = $state('');
	let longitude = $state('');
	const problem = $derived(placeProblem(latitude, longitude));

	let names = $state<string[]>([]);
	let typed = $state('');
	// What is typed and not yet added counts, so "type and save" works.
	const allNames = $derived(addName(names, typed));

	let album = $state('');

	const set = $derived.by((): BulkSet | null => {
		// without a year the text is saved as written; each photo's album decides the year
		if (kind === 'date') {
			return parsed?.value || parsed?.error === 'no_year' ? { date_text: dateText.trim() } : null;
		}
		if (kind === 'place') {
			return problem === null && (placeName.trim() || latitude.trim())
				? {
						place: {
							name: placeName.trim() || null,
							latitude: parseCoordinate(latitude),
							longitude: parseCoordinate(longitude)
						}
					}
				: null;
		}
		if (kind === 'tags_add') return allNames.length ? { add_tags: allNames } : null;
		if (kind === 'tags_remove') return allNames.length ? { remove_tags: allNames } : null;
		if (!album) return null;
		return kind === 'album_add' ? { add_album: album } : { remove_album: album };
	});

	async function send(change: BulkSet) {
		error = (await bulk.run(change)) ?? '';
		if (!error) onclose();
	}

	function submit(event: SubmitEvent) {
		event.preventDefault();
		if (set) void send(set);
	}

	function add() {
		names = allNames;
		typed = '';
	}
</script>

<Dialog.Root open onOpenChange={(open) => !open && onclose()}>
	<Dialog.Content onCloseAutoFocus={oncloseautofocus}>
		<Dialog.Header>
			<Dialog.Title>{TITLES[kind]({ count })}</Dialog.Title>
			<Dialog.Description>
				{kind === 'place' ? m.bulk_place_text() : m.bulk_all_text()}
			</Dialog.Description>
		</Dialog.Header>
		<form class="grid gap-4" onsubmit={submit}>
			{#if kind === 'date'}
				<Field
					label={m.bulk_date_label()}
					bind:value={dateText}
					hint={m.bulk_date_hint()}
					autocomplete="off"
					required
				/>
				<p role="status" class="min-h-5 text-sm">
					{#if checking}
						<span class="text-muted-foreground">{m.bulk_date_checking()}</span>
					{:else if parsed?.value}
						{m.bulk_date_result({
							date: formatDate(parsed.value, parsed.precision, parsed.approximate)
						})}
					{:else if parsed?.error === 'no_year'}
						<span class="text-muted-foreground">{m.bulk_date_no_year()}</span>
					{:else if parsed?.error}
						<span class="text-destructive">{dateErrorText(parsed.error)}</span>
					{/if}
				</p>
			{:else if kind === 'place'}
				<Field label={m.bulk_place_name()} bind:value={placeName} maxlength={200} />
				<div class="grid grid-cols-2 gap-2">
					<Field label={m.bulk_place_latitude()} bind:value={latitude} inputmode="decimal" />
					<Field label={m.bulk_place_longitude()} bind:value={longitude} inputmode="decimal" />
				</div>
				<p role="status" class="min-h-5 text-sm text-destructive">
					{problem === 'pair'
						? m.bulk_place_pair()
						: problem === 'range'
							? m.bulk_place_range()
							: ''}
				</p>
			{:else if kind === 'tags_add' || kind === 'tags_remove'}
				<div class="grid gap-2">
					<Label for="{id}-tag">{m.tag_name()}</Label>
					<div class="flex gap-2">
						<Input
							id="{id}-tag"
							bind:value={typed}
							list="{id}-tags"
							autocomplete="off"
							onkeydown={(event: KeyboardEvent) => {
								if (event.key === 'Enter') {
									event.preventDefault();
									add();
								}
							}}
						/>
						<Button type="button" variant="outline" onclick={add} disabled={!typed.trim()}>
							{m.tag_add()}
						</Button>
					</div>
					<datalist id="{id}-tags">
						{#each tags as tag (tag.id)}
							<option value={tag.name}></option>
						{/each}
					</datalist>
					<p class="text-sm text-muted-foreground">
						{kind === 'tags_add' ? m.tag_hint_add() : m.tag_hint_remove()}
					</p>
				</div>
				{#if names.length}
					<ul class="flex flex-wrap gap-2" aria-label={m.tag_chosen()}>
						{#each names as name (name)}
							<li>
								<Button
									type="button"
									variant="secondary"
									class="px-3"
									aria-label={m.tag_drop({ name })}
									onclick={() => (names = names.filter((n) => n !== name))}
								>
									{name}
									<XIcon aria-hidden="true" />
								</Button>
							</li>
						{/each}
					</ul>
				{/if}
			{:else}
				<OptionSelect
					label={m.bulk_album_label()}
					options={[
						{ value: '', label: m.bulk_album_choose() },
						...albums.map((a) => ({ value: a.id, label: a.name }))
					]}
					bind:value={album}
				/>
			{/if}
			{#if error}
				<p role="alert" class="text-sm text-destructive">{error}</p>
			{/if}
			<Dialog.Footer>
				{#if kind === 'date' || kind === 'place'}
					<Button
						type="button"
						variant="outline"
						disabled={bulk.busy}
						onclick={() => send(kind === 'date' ? { date_text: null } : { place: null })}
					>
						{kind === 'date' ? m.bulk_date_clear() : m.bulk_place_clear()}
					</Button>
				{/if}
				<Button type="button" variant="outline" onclick={onclose}>{m.cancel()}</Button>
				<Button type="submit" disabled={!set || checking || bulk.busy}>{m.bulk_apply()}</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
