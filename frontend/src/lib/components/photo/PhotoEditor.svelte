<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { beforeNavigate, goto, replaceState } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import ChevronLeftIcon from '@lucide/svelte/icons/chevron-left';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import DownloadIcon from '@lucide/svelte/icons/download';
	import KeyboardIcon from '@lucide/svelte/icons/keyboard';
	import Trash2Icon from '@lucide/svelte/icons/trash-2';
	import { toast } from 'svelte-sonner';
	import { onMount, tick, untrack } from 'svelte';
	import {
		api,
		type AlbumOut,
		type PhotoOut,
		type SuggestionOut,
		type SideEditOut,
		type TagOut,
		type UserOut
	} from '#lib/api/client.js';
	import { rememberAlbums } from '#lib/albums/recent.js';
	import AlbumPicker from '#lib/components/albums/AlbumPicker.svelte';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import ConflictDialog, { type Row } from '#lib/components/ConflictDialog.svelte';
	import AiActions from '#lib/components/review/AiActions.svelte';
	import KeyHelp from '#lib/components/review/KeyHelp.svelte';
	import FieldSuggestions from '#lib/components/review/FieldSuggestions.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Label } from '#lib/components/ui/label/index.js';
	import * as Tabs from '#lib/components/ui/tabs/index.js';
	import { Textarea } from '#lib/components/ui/textarea/index.js';
	import { errorText } from '#lib/errors.js';
	import { downloadJpeg } from '#lib/export/download.js';
	import { m } from '#lib/paraglide/messages.js';
	import {
		changedFields,
		conflicts,
		fromPhoto,
		rebase,
		toPatch,
		type Field,
		type PhotoForm
	} from '#lib/photos/form.js';
	import type { Neighbours } from '#lib/photos/neighbours.js';
	import { describeDate, storedReading } from '#lib/photos/dates.js';
	import { placeProblem } from '#lib/photos/fields.js';
	import { tabFrom, tabHash, type Tab } from '#lib/photos/tabs.js';
	import { DATE_OFFER, suggestionFor } from '#lib/photos/suggestionOrder.js';
	import { refreshReviewCount } from '#lib/review/count.svelte.js';
	import { sortSuggestions } from '#lib/review/format.js';
	import { editorAction, keyInput } from '#lib/review/keys.js';
	import { numberOf, sidesOf } from '#lib/suggestions/numbers.js';
	import DateField from './DateField.svelte';
	import ExportPreview from './ExportPreview.svelte';
	import HistoryPanel from './HistoryPanel.svelte';
	import QualityBars from './QualityBars.svelte';
	import SideCard from './SideCard.svelte';
	import TagInput from './TagInput.svelte';

	let {
		initial,
		user,
		albums,
		tags,
		neighbours,
		query
	}: {
		initial: PhotoOut;
		user: UserOut;
		albums: AlbumOut[];
		tags: TagOut[];
		neighbours: Promise<Neighbours | null>;
		// the grid filters, with the leading "?", to keep them on the links to other photos
		query: string;
	} = $props();

	// the grid filter "Rescan?" lists the photos below this total
	const RESCAN_BELOW = 40;

	// The page keys this component by photo, so the start value is all it ever needs.
	let photo = $state<PhotoOut>(untrack(() => initial));
	let base = $state<PhotoForm>(fromPhoto(untrack(() => initial)));
	let form = $state<PhotoForm>(fromPhoto(untrack(() => initial)));

	const isEditor = $derived(user.role === 'admin' || user.role === 'editor');
	const canEdit = $derived(isEditor && photo.deleted_at === null);
	// the side panel tab, kept in the URL hash; viewers only have the details
	let tab = $state<Tab>(untrack(() => tabFrom(page.url.hash, isEditor)));

	let saving = $state(false);
	// the side the keys act on
	let activeSide = $state<'front' | 'back'>('front');
	let helping = $state(false);
	type Card = {
		rotate(by: 90 | -90): void;
		crop(): Promise<void>;
		pending(): boolean;
		flush(keepalive?: boolean): Promise<void>;
		reveal(): void;
	};
	let front = $state<Card>();
	let back = $state<Card>();
	const sides = $state({ front: false, back: false });
	const cropping = $derived(sides.front || sides.back);
	const active = $derived(photo.back ? activeSide : 'front');
	let dateOffer = $state<string | null>(null);
	let dateRejected = $state(false);
	let conflict = $state<{ current: PhotoOut; rows: Field[] } | null>(null);
	let trashing = $state(false);
	let exporting = $state(false);

	async function exportJpeg() {
		exporting = true;
		const error = await downloadJpeg(photo.id);
		exporting = false;
		if (error) toast.error(error);
	}
	let leaving = false;
	// open crops with changes, by side
	const cropsDirty = $state({ front: false, back: false });

	const changed = $derived(changedFields(base, form));
	const unsaved = $derived(changed.length > 0 || cropsDirty.front || cropsDirty.back);

	// a turn that waits for its save
	const turning = $derived(!!front?.pending() || !!back?.pending());
	const saveTurns = (keepalive = false) =>
		void Promise.all([front?.flush(keepalive), back?.flush(keepalive)]);

	// Leaving with unsaved changes asks first: the browser asks when the tab is closed or reloaded.
	// A turn that waits is saved on the way out, within the app without asking.
	beforeNavigate(({ cancel, type }) => {
		saveTurns();
		if (leaving) return;
		if (type === 'leave') {
			if (unsaved || turning) cancel();
		} else if (unsaved && !confirm(m.photopage_leave())) cancel();
	});
	const problem = $derived(placeProblem(form.latitude, form.longitude));
	const albumNames = $derived(
		new Map([...photo.albums, ...albums].map((album) => [album.id, album.name]))
	);
	const pickable = $derived([...albumNames].map(([id, name]) => ({ id, name })));
	// The date text is read against the album the backend uses when it saves: the one the photo was
	// imported into, else the only one.
	const dateAlbum = $derived(
		photo.origin_album_id ?? (form.albums.length === 1 ? form.albums[0] : null)
	);
	const stored = $derived(storedReading(photo));

	const labels: Record<Field, () => string> = {
		own_description: () => m.photopage_field_own_description(),
		back_text: () => m.photopage_field_back_text(),
		back_names: () => m.photopage_field_back_names(),
		caption: () => m.photopage_field_caption(),
		date_text: () => m.photopage_field_date(),
		place: () => m.photopage_field_place(),
		tags: () => m.photopage_field_tags(),
		albums: () => m.photopage_field_albums()
	};

	// The saved photo moved on to `current`. What `from` was filled from and I did not touch follows
	// it; what I changed since stays mine, so nothing typed is lost.
	function follow(current: PhotoOut, from: PhotoForm = base) {
		const next = fromPhoto(current);
		form = rebase(from, form, next);
		base = next;
		photo = current;
	}

	async function reload() {
		const { data } = await api.GET('/photos/{photo_id}', {
			params: { path: { photo_id: photo.id } }
		});
		if (data) follow(data);
	}

	async function save(fields: Field[] = changed, retries = 3) {
		if (saving || fields.length === 0) return;
		saving = true;
		let again = false;
		const sent = $state.snapshot(form);
		try {
			const { data, error, response } = await api.PATCH('/photos/{photo_id}', {
				params: { path: { photo_id: photo.id } },
				body: toPatch(sent, fields, photo.version)
			});
			if (data) {
				if (fields.includes('albums'))
					rememberAlbums(
						user.id,
						sent.albums.filter((album) => !base.albums.includes(album))
					);
				follow(data, sent);
				toast.success(m.photopage_saved());
			} else if (response.status === 409) {
				const current = (error as { current?: PhotoOut } | undefined)?.current;
				if (current) again = askWhich(current);
				else await reload();
			} else {
				toast.error(errorText(error, response));
			}
		} catch {
			toast.error(m.error_unknown());
		} finally {
			saving = false;
		}
		// nothing clashed: my changes go on top of what is saved now
		if (again && retries > 0) await save(undefined, retries - 1);
	}

	// Asks which value to keep when both people changed a field to different values. Returns whether
	// the save should simply be sent again on top of the current photo.
	function askWhich(current: PhotoOut): boolean {
		const rows = conflicts(base, form, fromPhoto(current));
		if (rows.length > 0) {
			conflict = { current, rows };
			return false;
		}
		follow(current);
		if (changed.length > 0) return true;
		toast.success(m.photopage_saved()); // the other person saved what I wanted
		return false;
	}

	function keepMine() {
		if (!conflict) return;
		const { current } = conflict;
		conflict = null;
		follow(current); // my changes stay on top of what is saved now, and only they differ
		void save();
	}

	function takeTheirs() {
		if (!conflict) return;
		const next = fromPhoto(conflict.current);
		photo = conflict.current;
		base = next;
		form = fromPhoto(conflict.current);
		conflict = null;
	}

	function shown(field: Field, from: PhotoForm): string {
		const none = m.photopage_none();
		switch (field) {
			case 'place': {
				const coordinates =
					from.latitude && from.longitude ? `${from.latitude}, ${from.longitude}` : '';
				return [from.place_name.trim(), coordinates].filter(Boolean).join(' · ') || none;
			}
			case 'tags':
				return from.tags.join(', ') || none;
			case 'albums':
				return from.albums.map((id) => albumNames.get(id) ?? id).join(', ') || none;
			default:
				return from[field].trim() || none;
		}
	}

	const conflictRows = $derived.by<Row[] | null>(() => {
		if (!conflict) return null;
		const theirs = fromPhoto(conflict.current);
		const reading = storedReading(conflict.current);
		return conflict.rows.map((field) => ({
			key: field,
			label: labels[field](),
			mine: shown(field, form),
			theirs: (field === 'date_text' && reading && describeDate(reading)) || shown(field, theirs)
		}));
	});

	// A side was changed: the photo has a new version and the side a new edit version.
	function sideEdited(kind: 'front' | 'back', out: SideEditOut) {
		const side = photo[kind];
		if (!side) return;
		photo = {
			...photo,
			version: out.photo_version,
			[kind]: {
				...side,
				rotation: out.rotation,
				crop: out.crop,
				crop_origin: out.crop_origin,
				edit_version: out.edit_version
			}
		};
	}

	// What the models suggest for this photo, decided one by one next to the field.
	let suggestions = $state<SuggestionOut[]>([]);
	let deciding = $state(false);
	const forField = (field: string, side?: string) =>
		suggestions.filter((s) => s.field === field && (side === undefined || s.side_id === side));

	async function loadSuggestions() {
		if (!isEditor) return;
		try {
			const { data } = await api.GET('/suggestions', {
				params: { query: { photo_id: photo.id, state: 'open' } }
			});
			if (data) suggestions = sortSuggestions(data, sideIds);
		} catch {
			// the suggestions are an extra: the page works without them
		}
	}
	onMount(() => void loadSuggestions());

	// the digits 1 to 9 accept the suggestion of their type; 1 also the date the field offers
	const sideIds = $derived(sidesOf(photo));
	// only while the details are open, where the suggestions and the date offer are
	const numbered = $derived(canEdit && tab === 'details');
	const keyOf = (s: SuggestionOut) => (numbered ? (numberOf(s, sideIds) ?? undefined) : undefined);
	const dateKey = $derived(numbered && dateOffer !== null ? DATE_OFFER : undefined);

	// Both decisions go through the server; the photo and the suggestions are read again after.
	async function decide(work: () => Promise<{ error?: unknown; response: Response }>) {
		deciding = true;
		try {
			const { error, response } = await work();
			if (response.ok) toast.success(m.photopage_saved());
			else toast.error(errorText(error, response));
		} catch {
			toast.error(m.error_unknown());
		} finally {
			deciding = false;
			await reload();
			await loadSuggestions();
			void refreshReviewCount(true);
		}
	}

	const acceptSuggestion = (s: SuggestionOut, value?: unknown) =>
		decide(() =>
			api.POST('/suggestions/{suggestion_id}/accept', {
				params: { path: { suggestion_id: s.id } },
				body: { version: photo.version, ...(value === undefined ? {} : { value }) }
			})
		);

	const ignoreSuggestion = (s: SuggestionOut) =>
		decide(() =>
			api.POST('/suggestions/{suggestion_id}/ignore', {
				params: { path: { suggestion_id: s.id } }
			})
		);

	const undoAuto = () =>
		decide(() => api.POST('/ai/auto/undo', { body: { photo_ids: [photo.id] } }));

	async function sideStale() {
		toast.error(m.error_version_conflict_side());
		await reload();
	}

	async function trash() {
		trashing = false;
		try {
			const { error, response } = await api.POST('/photos/bulk', {
				body: { items: [{ photo_id: photo.id, version: photo.version }], set: { trash: true } }
			});
			if (response.ok) {
				toast.success(m.photopage_trashed());
				leaving = true;
				// eslint-disable-next-line svelte/no-navigation-without-resolve -- resolve() plus the grid filters
				await goto(keep(resolve('/')));
			} else {
				toast.error(errorText(error, response));
				if (response.status === 409) await reload();
			}
		} catch {
			toast.error(m.error_unknown());
		}
	}

	const keep = (path: string) => path + query;

	// the URL follows a tab the person picks, never the other way round
	const showTab = (value: Tab) =>
		// eslint-disable-next-line svelte/no-navigation-without-resolve -- the path of this page, plus the hash
		replaceState(page.url.pathname + page.url.search + tabHash(value), page.state);

	// relative: sr-only text in a scrolling column would otherwise make the page itself scroll
	const panel = 'relative grid content-start gap-6 text-base desk:min-h-0 desk:overflow-y-auto';

	// the neighbours the keys go to, known when the page has asked for them
	let near = $state<Neighbours | null>(null);
	$effect(() => {
		let live = true;
		void neighbours.then((found) => live && (near = found)).catch(() => {});
		return () => (live = false);
	});

	function onkeydown(event: KeyboardEvent) {
		if (event.defaultPrevented || helping || conflict || trashing) return;
		const target = event.target as Element | null;
		// a dialog (the zoomed image) has its own keys
		if (target?.closest?.('[role="dialog"]')) return;
		const action = editorAction(keyInput(event));
		if (!action) return;
		// while a crop is open it takes the keys of its own (Escape closes it)
		if (cropping && ['leave', 'crop', 'rotate', 'flip'].includes(action.type)) return;
		event.preventDefault();
		switch (action.type) {
			case 'next':
			case 'previous': {
				const id = action.type === 'next' ? near?.next : near?.prev;
				// eslint-disable-next-line svelte/no-navigation-without-resolve -- resolve() plus the grid filters
				if (id) void goto(keep(resolve('/photos/[id]', { id })) + tabHash(tab));
				break;
			}
			case 'leave':
				// eslint-disable-next-line svelte/no-navigation-without-resolve -- resolve() plus the grid filters
				void goto(keep(resolve('/')));
				break;
			case 'help':
				helping = true;
				break;
			case 'flip':
				if (!photo.back) break;
				activeSide = active === 'front' ? 'back' : 'front';
				void tick().then(() => (activeSide === 'front' ? front : back)?.reveal());
				break;
			case 'rotate':
				(active === 'front' ? front : back)?.rotate(action.by);
				break;
			case 'crop':
				void (active === 'front' ? front : back)?.crop();
				break;
			case 'accept': {
				if (!numbered || deciding) break;
				const picked = suggestionFor(action.n, {
					suggestions,
					sides: sideIds,
					dateOffer: dateOffer !== null
				});
				if (!picked) break;
				if (picked.kind === 'date') {
					if (dateOffer) form.date_text = dateOffer;
				} else void acceptSuggestion(picked.suggestion);
				break;
			}
		}
	}
</script>

<!-- a hash typed or followed on this very page is not a new page, so the tab follows it here -->
<svelte:window
	{onkeydown}
	onpagehide={() => saveTurns(true)}
	onhashchange={() => (tab = tabFrom(location.hash, isEditor))}
/>

{#snippet suggested(field: string, side?: string)}
	<FieldSuggestions
		items={forField(field, side)}
		{photo}
		busy={deciding}
		{keyOf}
		onaccept={acceptSuggestion}
		onignore={ignoreSuggestion}
	/>
{/snippet}

{#snippet fields()}
	<form
		class="grid gap-4"
		aria-labelledby="fields-title"
		onsubmit={(event) => {
			event.preventDefault();
			void save();
		}}
	>
		<h2 id="fields-title" class="text-lg font-semibold">{m.photopage_fields()}</h2>

		<DateField
			bind:value={form.date_text}
			albumId={dateAlbum}
			{stored}
			readonly={!canEdit}
			bind:rejected={dateRejected}
			bind:offer={dateOffer}
			offerKey={dateKey}
		/>
		{#if photo.origins.date === 'auto'}
			<div class="flex flex-wrap items-center gap-2 text-sm" data-testid="auto-mark">
				<span class="rounded bg-muted px-1.5 py-0.5 text-xs font-medium">{m.review_auto()}</span>
				{m.review_auto_text()}
				{#if canEdit}
					<Button variant="outline" disabled={deciding} onclick={undoAuto} data-testid="auto-undo">
						{m.review_auto_undo()}
					</Button>
				{/if}
			</div>
		{/if}
		{#if canEdit}
			{@render suggested('date')}
		{/if}

		<div class="grid gap-2">
			<Label for="own-description">{m.photopage_field_own_description()}</Label>
			<Textarea id="own-description" bind:value={form.own_description} readonly={!canEdit} />
		</div>
		<div class="grid gap-2">
			<Label for="back-text">{m.photopage_field_back_text()}</Label>
			<Textarea id="back-text" bind:value={form.back_text} readonly={!canEdit} />
			{#if canEdit}{@render suggested('back_text')}{/if}
		</div>
		<div class="grid gap-2">
			<Label for="back-names">{m.photopage_field_back_names()}</Label>
			<Textarea
				id="back-names"
				bind:value={form.back_names}
				readonly={!canEdit}
				aria-describedby="back-names-hint"
			/>
			<p id="back-names-hint" class="text-sm text-muted-foreground">
				{m.photopage_back_names_hint()}
			</p>
			{#if canEdit}{@render suggested('names')}{/if}
		</div>
		<div class="grid gap-2">
			<Label for="caption">{m.photopage_field_caption()}</Label>
			<Textarea id="caption" bind:value={form.caption} readonly={!canEdit} />
			{#if canEdit}{@render suggested('caption')}{/if}
		</div>

		<fieldset class="grid gap-2">
			<legend class="mb-2 text-sm font-medium">{m.photopage_field_place()}</legend>
			<div class="grid gap-2">
				<Label for="place-name">{m.photopage_place_name()}</Label>
				<Input id="place-name" bind:value={form.place_name} readonly={!canEdit} />
			</div>
			<div class="grid grid-cols-2 gap-2">
				<div class="grid gap-2">
					<Label for="latitude">{m.photopage_latitude()}</Label>
					<Input
						id="latitude"
						inputmode="decimal"
						bind:value={form.latitude}
						readonly={!canEdit}
						aria-invalid={problem !== null}
						aria-describedby={problem ? 'place-problem' : undefined}
					/>
				</div>
				<div class="grid gap-2">
					<Label for="longitude">{m.photopage_longitude()}</Label>
					<Input
						id="longitude"
						inputmode="decimal"
						bind:value={form.longitude}
						readonly={!canEdit}
						aria-invalid={problem !== null}
						aria-describedby={problem ? 'place-problem' : undefined}
					/>
				</div>
			</div>
			{#if problem}
				<p id="place-problem" class="text-sm text-destructive">
					{problem === 'pair' ? m.bulk_place_pair() : m.bulk_place_range()}
				</p>
			{/if}
			{#if canEdit}{@render suggested('place')}{/if}
		</fieldset>

		<TagInput
			bind:tags={form.tags}
			known={tags.map((tag) => tag.name)}
			label={m.photopage_field_tags()}
			readonly={!canEdit}
		/>

		{#if canEdit}
			<AlbumPicker
				albums={pickable}
				bind:value={form.albums}
				userId={user.id}
				label={m.photopage_field_albums()}
			/>
		{:else}
			<fieldset class="grid gap-1">
				<legend class="mb-1 text-sm font-medium">{m.photopage_field_albums()}</legend>
				<p class="text-sm">
					{photo.albums.map((album) => album.name).join(', ') || m.photopage_none()}
				</p>
			</fieldset>
		{/if}

		{#if canEdit}
			<div
				class="sticky bottom-[var(--nav-h)] z-[5] flex flex-wrap items-center gap-3 bg-background py-2 md:bottom-0"
			>
				<Button
					type="submit"
					disabled={saving || changed.length === 0 || problem !== null || dateRejected}
					data-testid="save"
				>
					{m.photopage_save()}
				</Button>
				{#if changed.length > 0}
					<p class="text-sm text-muted-foreground" role="status">{m.photopage_unsaved()}</p>
				{/if}
			</div>
		{/if}
	</form>
{/snippet}

<div
	class="mx-auto grid max-w-6xl gap-4 p-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] desk:h-[calc(100dvh-3.5rem)] desk:grid-rows-[auto_minmax(0,1fr)]"
	data-testid="photo-page"
>
	<header class="grid gap-2 lg:col-span-2">
		<PageTitle title={m.photopage_title()} />
		<div class="flex flex-wrap items-center gap-2">
			<Button variant="link" class="px-0" href={keep(resolve('/'))}>{m.photos_title()}</Button>
			<h1 class="text-xl font-semibold">{m.photopage_title()}</h1>
			<Button
				variant="outline"
				aria-keyshortcuts="?"
				onclick={() => (helping = true)}
				data-testid="show-keys"
			>
				<KeyboardIcon aria-hidden="true" />
				{m.keys_show()}
			</Button>
			<Button
				variant="outline"
				href="/api/v1/photos/{photo.id}/download"
				download
				data-testid="download"
			>
				<DownloadIcon aria-hidden="true" />
				{m.photopage_download()}
			</Button>
			{#if !photo.deleted_at}
				<Button
					variant="outline"
					disabled={exporting}
					onclick={exportJpeg}
					data-testid="download-jpeg"
				>
					<DownloadIcon aria-hidden="true" />
					{m.photopage_download_jpeg()}
				</Button>
			{/if}
			{#if canEdit}
				<AiActions photoId={photo.id} />
				<Button variant="destructive" onclick={() => (trashing = true)}>
					<Trash2Icon aria-hidden="true" />
					{m.photopage_trash()}
				</Button>
			{/if}
			<nav class="ml-auto flex gap-2" aria-label={m.photopage_neighbours()}>
				<Button
					variant="outline"
					class="aria-disabled:pointer-events-none aria-disabled:opacity-50"
					href={keep(resolve('/photos/[id]', { id: near?.prev ?? photo.id })) + tabHash(tab)}
					disabled={!near?.prev}
					data-testid="previous"
				>
					<ChevronLeftIcon aria-hidden="true" />
					{m.photopage_previous()}
				</Button>
				<Button
					variant="outline"
					class="aria-disabled:pointer-events-none aria-disabled:opacity-50"
					href={keep(resolve('/photos/[id]', { id: near?.next ?? photo.id })) + tabHash(tab)}
					disabled={!near?.next}
					data-testid="next"
				>
					{m.photopage_next()}
					<ChevronRightIcon aria-hidden="true" />
				</Button>
			</nav>
		</div>
		{#if photo.deleted_at}
			<p role="status" class="rounded-lg border border-amber-500 p-3 text-sm">
				{m.photopage_in_trash()}
			</p>
		{/if}
	</header>

	<div
		class="relative grid content-start gap-4 desk:min-h-0 {cropping
			? 'desk:grid-rows-none desk:overflow-y-auto'
			: photo.back
				? 'desk:grid-rows-[minmax(0,1fr)_minmax(0,1fr)]'
				: 'desk:grid-rows-[minmax(0,1fr)_auto]'}"
	>
		{#if photo.front}
			<div class="grid gap-2 {cropping ? '' : 'desk:min-h-0 desk:grid-rows-[minmax(0,1fr)_auto]'}">
				<SideCard
					bind:this={front}
					kind="front"
					side={photo.front}
					photoVersion={photo.version}
					{canEdit}
					bind:cropping={sides.front}
					fit={!cropping}
					active={photo.back !== null && active === 'front'}
					onedited={(out: SideEditOut) => sideEdited('front', out)}
					onreload={reload}
					onstale={sideStale}
					ondirty={(dirty: boolean) => (cropsDirty.front = dirty)}
				/>
				{#if canEdit}{@render suggested('rotation', photo.front.id)}{/if}
			</div>
		{/if}
		{#if photo.back}
			<div class="grid gap-2 {cropping ? '' : 'desk:min-h-0 desk:grid-rows-[minmax(0,1fr)_auto]'}">
				<SideCard
					bind:this={back}
					kind="back"
					side={photo.back}
					photoVersion={photo.version}
					{canEdit}
					bind:cropping={sides.back}
					fit={!cropping}
					active={active === 'back'}
					onedited={(out: SideEditOut) => sideEdited('back', out)}
					onreload={reload}
					onstale={sideStale}
					ondirty={(dirty: boolean) => (cropsDirty.back = dirty)}
				/>
				{#if canEdit}{@render suggested('rotation', photo.back.id)}{/if}
			</div>
		{:else}
			<p class="text-sm text-muted-foreground">{m.session_back_missing()}</p>
		{/if}
	</div>

	{#if isEditor}
		<Tabs.Root
			bind:value={tab}
			activationMode="manual"
			onValueChange={(value) => showTab(value as Tab)}
			class="min-w-0 gap-4 desk:grid desk:min-h-0 desk:grid-rows-[auto_minmax(0,1fr)]"
		>
			<Tabs.List
				variant="line"
				aria-label={m.photopage_tabs()}
				class="h-auto w-full max-w-full justify-start overflow-x-auto border-b p-0"
			>
				<Tabs.Trigger value="details" class="min-h-11 flex-none px-3">
					{m.photopage_fields()}
				</Tabs.Trigger>
				<Tabs.Trigger value="quality" class="min-h-11 flex-none px-3">
					{m.photopage_tab_quality()}
				</Tabs.Trigger>
				<Tabs.Trigger value="history" class="min-h-11 flex-none px-3">
					{m.photopage_history()}
				</Tabs.Trigger>
			</Tabs.List>
			<!-- the details stay mounted (typed text, the date check); the others only while shown -->
			<Tabs.Content value="details" class={panel}>
				{@render fields()}
			</Tabs.Content>
			<Tabs.Content value="quality" class={panel}>
				{#if tab === 'quality'}
					<section class="grid gap-2" aria-labelledby="quality-title" data-testid="quality-panel">
						<h2 id="quality-title" class="text-lg font-semibold">{m.quality_title()}</h2>
						{#if photo.quality}
							<div class="max-w-xs">
								<QualityBars quality={photo.quality} />
							</div>
							{#if photo.quality.total < RESCAN_BELOW}
								<p class="text-sm text-muted-foreground">{m.quality_rescan()}</p>
							{/if}
						{:else}
							<p class="text-sm text-muted-foreground">{m.quality_pending()}</p>
						{/if}
					</section>
					<ExportPreview photoId={photo.id} version={photo.version} />
				{/if}
			</Tabs.Content>
			<Tabs.Content value="history" class={panel}>
				{#if tab === 'history'}
					<HistoryPanel
						photoId={photo.id}
						version={photo.version}
						albums={albumNames}
						canUndo={canEdit}
						onphoto={(updated: PhotoOut) => follow(updated)}
						onreload={reload}
					/>
				{/if}
			</Tabs.Content>
		</Tabs.Root>
	{:else}
		<div class={panel}>
			{@render fields()}
		</div>
	{/if}
</div>

<KeyHelp bind:open={helping} scope="editor" />

<ConflictDialog
	title={m.photopage_conflict_title()}
	text={m.photopage_conflict_text()}
	rows={conflictRows}
	busy={saving}
	onkeep={keepMine}
	ontake={takeTheirs}
	oncancel={() => (conflict = null)}
/>

<ConfirmDialog
	open={trashing}
	title={m.photopage_trash_title()}
	description={m.photopage_trash_text()}
	confirm={m.photopage_trash()}
	destructive
	onconfirm={trash}
	oncancel={() => (trashing = false)}
/>
