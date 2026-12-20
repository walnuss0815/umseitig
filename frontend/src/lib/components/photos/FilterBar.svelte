<script lang="ts">
	import type { AlbumOut, TagOut } from '#lib/api/client.js';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import { hasFilter, type PhotoQuery } from '#lib/photos/query.js';

	let {
		query,
		albums,
		tags,
		editor,
		onchange
	}: {
		query: PhotoQuery;
		albums: AlbumOut[];
		tags: TagOut[];
		// the quality of a scan is for editors
		editor: boolean;
		onchange: (query: PhotoQuery) => void;
	} = $props();

	// "All" is a value of its own; the select has no empty choice.
	const ALL = 'all';
	const albumOptions = $derived([
		{ value: ALL, label: m.filter_all_albums() },
		...albums.map((album) => ({ value: album.id, label: album.name }))
	]);
	const tagOptions = $derived([
		{ value: ALL, label: m.filter_all_tags() },
		...tags.map((tag) => ({ value: tag.id, label: tag.name }))
	]);
	const pick = (value: string) => (value === ALL ? undefined : value);
	const exportedOptions = $derived([
		{ value: ALL, label: m.filter_exported_all() },
		{ value: 'yes', label: m.filter_exported_yes() },
		{ value: 'no', label: m.filter_exported_no() }
	]);
</script>

<form
	aria-label={m.filter_label()}
	class="grid gap-3 sm:grid-cols-2 {editor
		? 'lg:grid-cols-[1fr_1fr_1fr_auto_auto_auto_auto_auto_auto]'
		: 'lg:grid-cols-[1fr_1fr_1fr_auto_auto_auto]'} lg:items-end"
	onsubmit={(event) => event.preventDefault()}
>
	<OptionSelect
		label={m.filter_album()}
		options={albumOptions}
		value={query.album_id ?? ALL}
		onchange={(value: string) => onchange({ ...query, album_id: pick(value) })}
	/>
	<OptionSelect
		label={m.filter_tag()}
		options={tagOptions}
		value={query.tag_id ?? ALL}
		onchange={(value: string) => onchange({ ...query, tag_id: pick(value) })}
	/>
	<OptionSelect
		label={m.filter_exported()}
		options={exportedOptions}
		value={query.exported === undefined ? ALL : query.exported ? 'yes' : 'no'}
		onchange={(value: string) =>
			onchange({ ...query, exported: value === ALL ? undefined : value === 'yes' })}
	/>
	<label class="flex min-h-11 items-center gap-2 text-sm">
		<input
			type="checkbox"
			class="size-5 shrink-0"
			checked={query.undated ?? false}
			onchange={(event) => onchange({ ...query, undated: event.currentTarget.checked })}
		/>
		{m.filter_undated()}
	</label>
	<label class="flex min-h-11 items-center gap-2 text-sm">
		<input
			type="checkbox"
			class="size-5 shrink-0"
			checked={query.crop_check ?? false}
			onchange={(event) => onchange({ ...query, crop_check: event.currentTarget.checked })}
		/>
		{m.filter_crop_check()}
	</label>
	{#if editor}
		<label class="flex min-h-11 items-center gap-2 text-sm">
			<input
				type="checkbox"
				class="size-5 shrink-0"
				checked={query.rescan ?? false}
				onchange={(event) => onchange({ ...query, rescan: event.currentTarget.checked })}
			/>
			{m.filter_rescan()}
		</label>
		<label class="flex min-h-11 items-center gap-2 text-sm">
			<input
				type="checkbox"
				class="size-5 shrink-0"
				checked={query.open_suggestions ?? false}
				onchange={(event) => onchange({ ...query, open_suggestions: event.currentTarget.checked })}
			/>
			{m.filter_open_suggestions()}
		</label>
		<label class="flex min-h-11 items-center gap-2 text-sm">
			<input
				type="checkbox"
				class="size-5 shrink-0"
				checked={query.auto_dates ?? false}
				onchange={(event) => onchange({ ...query, auto_dates: event.currentTarget.checked })}
			/>
			{m.filter_auto_dates()}
		</label>
	{/if}
	{#if hasFilter(query)}
		<Button variant="ghost" class="px-3" onclick={() => onchange({})}>{m.filter_reset()}</Button>
	{/if}
</form>
