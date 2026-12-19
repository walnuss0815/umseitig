<script lang="ts">
	import { beforeNavigate } from '$app/navigation';
	import { toast } from 'svelte-sonner';
	import { untrack } from 'svelte';
	import { api, type AlbumDetail } from '#lib/api/client.js';
	import { changes, differences, formOf, type Difference, type Patch } from '#lib/albums/form.js';
	import AreaField from '#lib/components/AreaField.svelte';
	import ConflictDialog, { type Row } from '#lib/components/ConflictDialog.svelte';
	import Field from '#lib/components/Field.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import { readDate } from '#lib/photos/dateReading.svelte.js';
	import { dateErrorText, formatDate } from '#lib/photos/dates.js';
	import { placeProblem } from '#lib/photos/fields.js';

	// Edits one album. `album` is what the server has now; the form keeps what it was made from
	// (`base`), so a change from outside never looks like an edit of this form. Mounted once per
	// album; a conflict with someone else's save is settled in a dialog.
	let {
		album,
		onsaved,
		busy = $bindable(false)
	}: { album: AlbumDetail; onsaved: () => void; busy?: boolean } = $props();

	let base = $state.raw(untrack(() => album));
	// The version the next save is checked against: ours, until a save of ours moves it on.
	let version = $state(untrack(() => album.version));
	let form = $state(untrack(() => formOf(album)));
	let error = $state('');
	let status = $state('');
	// `form`: the refused save was the form's (else only the cover)
	let conflict = $state<{
		patch: Patch;
		rows: Difference[];
		current: AlbumDetail;
		// the album the refused edit started from
		was: AlbumDetail;
		form: boolean;
	} | null>(null);

	const patch = $derived(changes(form, base));
	const problem = $derived(placeProblem(form.latitude, form.longitude));
	const dirty = $derived(Object.keys(patch).length > 0);

	// Leaving with unsaved changes asks first: the browser asks when the tab is closed or reloaded.
	let leaving = false;
	beforeNavigate(({ cancel, type }) => {
		if (leaving || !dirty) return;
		if (type === 'leave') cancel();
		else if (!confirm(m.photopage_leave())) cancel();
	});

	// The server reads the period; it is the one source of truth for what a text means.
	const reading = readDate(() => form.period_text);
	const parsed = $derived(reading.result);
	const checking = $derived(reading.checking);

	const LABELS: Record<Difference['key'], () => string> = {
		name: m.album_name,
		description: m.album_description,
		period_text: m.album_period,
		place: m.album_place,
		notes: m.album_notes,
		cover: m.album_cover
	};
	const COVERS: Record<string, () => string> = {
		auto: m.album_cover_auto,
		envelope: m.album_cover_envelope,
		photo: m.album_cover_photo
	};
	const shown = (row: Difference, value: string) =>
		(row.key === 'cover' ? COVERS[value]?.() : value) || m.album_conflict_empty();
	const conflictRows = $derived.by<Row[] | null>(() =>
		conflict
			? conflict.rows.map((row) => ({
					key: row.key,
					label: LABELS[row.key](),
					mine: shown(row, row.mine),
					theirs: shown(row, row.theirs)
				}))
			: null
	);

	// The form shows its errors; the cover choice lives outside it and says so in a toast.
	function fail(text: string, inForm: boolean) {
		if (inForm) error = text;
		else toast.error(text);
	}

	// Sends `wanted` against `at`: the saved album, or null (with the error or the conflict shown).
	async function save(
		wanted: Patch,
		form: boolean,
		was: AlbumDetail,
		at = version
	): Promise<AlbumDetail | null> {
		busy = true;
		error = status = '';
		try {
			const {
				data,
				error: err,
				response
			} = await api.PATCH('/albums/{album_id}', {
				params: { path: { album_id: album.id } },
				body: { ...wanted, version: at }
			});
			if (data) {
				version = data.version;
				onsaved();
				if (!form) toast.success(m.album_cover_saved());
				return data;
			}
			const body = err as { detail?: string; current?: AlbumDetail } | undefined;
			if (response.status === 409 && body?.detail === 'version_conflict' && body.current) {
				conflict = {
					patch: wanted,
					rows: differences(wanted, body.current, was),
					current: body.current,
					was,
					form
				};
				// someone changed other fields: nothing to decide, ours go on top
				if (conflict.rows.length === 0) return await keepMine();
			} else {
				fail(errorText(err, response), form);
			}
		} catch {
			fail(m.error_unknown(), form);
		} finally {
			busy = false;
		}
		return null;
	}

	function adopt(saved: AlbumDetail) {
		base = saved;
		form = formOf(saved);
	}

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!dirty || problem) return;
		const saved = await save(patch, true, base);
		if (saved) {
			adopt(saved);
			status = m.saved();
		}
	}

	// Our changes on top of the current album; the saved album, or null.
	async function keepMine(): Promise<AlbumDetail | null> {
		if (!conflict) return null;
		const { patch: wanted, current, was, form: isForm } = conflict;
		conflict = null;
		const saved = await save(wanted, isForm, was, current.version);
		if (saved && isForm) {
			adopt(saved);
			status = m.saved();
		}
		return saved;
	}

	function takeTheirs() {
		if (!conflict) return;
		const { current, form: isForm } = conflict;
		conflict = null;
		version = current.version;
		if (isForm) adopt(current);
		onsaved();
	}

	// The album is deleted: nothing left to keep.
	export function discard() {
		leaving = true;
	}

	// For the cover choice, which lives outside the form: saved at once, the form stays as it is.
	export async function setCover(side: string | null) {
		if (busy) return;
		await save({ cover_side_id: side }, false, album);
	}
</script>

<form class="grid gap-4" onsubmit={submit} aria-label={m.album_edit()}>
	<Field
		label={m.album_name()}
		bind:value={form.name}
		required
		pattern=".*\S.*"
		maxlength={200}
		autocomplete="off"
	/>
	<AreaField label={m.album_description()} bind:value={form.description} />
	<div class="grid gap-2">
		<Field
			label={m.album_period()}
			bind:value={form.period_text}
			hint={m.album_period_hint()}
			maxlength={200}
			autocomplete="off"
		/>
		<p role="status" class="min-h-5 text-sm">
			{#if checking}
				<span class="text-muted-foreground">{m.bulk_date_checking()}</span>
			{:else if parsed?.value}
				{m.bulk_date_result({
					date: [
						formatDate(parsed.value, parsed.precision, parsed.approximate),
						...(parsed.end ? [formatDate(parsed.end, 'day', false)] : [])
					].join(' – ')
				})}
			{:else if parsed?.error}
				<span class="text-destructive">{dateErrorText(parsed.error)}</span>
			{/if}
		</p>
	</div>
	<Field label={m.bulk_place_name()} bind:value={form.place_name} maxlength={200} />
	<div class="grid grid-cols-2 gap-2">
		<Field label={m.bulk_place_latitude()} bind:value={form.latitude} inputmode="decimal" />
		<Field label={m.bulk_place_longitude()} bind:value={form.longitude} inputmode="decimal" />
	</div>
	{#if problem}
		<p role="alert" class="text-sm text-destructive">
			{problem === 'pair' ? m.bulk_place_pair() : m.bulk_place_range()}
		</p>
	{/if}
	<AreaField label={m.album_notes()} bind:value={form.notes} />
	{#if error}
		<p role="alert" class="text-sm text-destructive">{error}</p>
	{/if}
	{#if status}
		<p role="status" class="text-sm">{status}</p>
	{/if}
	<Button type="submit" class="justify-self-start" disabled={!dirty || !!problem || busy}>
		{m.save()}
	</Button>
</form>

<ConflictDialog
	title={m.album_conflict_title()}
	text={m.album_conflict_text()}
	rows={conflictRows}
	{busy}
	onkeep={() => void keepMine()}
	ontake={takeTheirs}
	oncancel={() => (conflict = null)}
/>
