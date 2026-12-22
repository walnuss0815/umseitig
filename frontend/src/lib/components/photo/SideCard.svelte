<script lang="ts" module>
	// The card whose crop editor was opened or focused last: Escape closes that one only.
	let cropOwner: symbol | null = null;
</script>

<script lang="ts">
	import CropIcon from '@lucide/svelte/icons/crop';
	import RotateCcwIcon from '@lucide/svelte/icons/rotate-ccw';
	import RotateCwIcon from '@lucide/svelte/icons/rotate-cw';
	import { tick } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { api, type PhotoSideOut, type SideEditOut } from '#lib/api/client.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import { FULL, copy, sameCorners, type Corners } from '#lib/photos/crop.js';
	import type { Rotation } from '#lib/photos/rotate.js';
	import { Turns } from '#lib/photos/turns.svelte.js';
	import CropEditor from './CropEditor.svelte';
	import SideImage from './SideImage.svelte';

	let {
		kind,
		side,
		photoVersion,
		canEdit,
		cropping = $bindable(false),
		active = false,
		fit = true,
		onedited,
		onreload,
		onstale,
		ondirty
	}: {
		kind: 'front' | 'back';
		side: PhotoSideOut;
		photoVersion: number;
		canEdit: boolean;
		// whether the crop editor is open
		cropping?: boolean;
		// the side the keys act on, marked when both sides are shown
		active?: boolean;
		// whether, on a desk screen, the card shares the height of the page with the other side
		fit?: boolean;
		onedited: (out: SideEditOut) => void;
		// reads the photo again, with its new version
		onreload: () => Promise<void>;
		onstale: () => void;
		// whether an open crop has changes that are not saved
		ondirty: (dirty: boolean) => void;
	} = $props();

	const me = Symbol();
	$effect(() => () => {
		if (cropOwner === me) cropOwner = null;
	});

	const label = $derived(kind === 'front' ? m.photopage_front() : m.photopage_back());

	let busy = $state(false);
	let draft = $state<Corners>(FULL);
	let cropButton = $state<HTMLElement | null>(null);
	let root = $state<HTMLElement>();

	// the key to the other side brings its card into view and focuses it
	export function reveal() {
		root?.scrollIntoView({ block: 'nearest' });
		root?.focus({ preventScroll: true });
	}

	// What would be saved: the full image means no crop.
	const wanted = $derived(sameCorners(draft, FULL) ? null : draft);
	const saved = $derived(side.crop as Corners | null);
	const dirty = $derived(!sameCorners(wanted, saved));

	$effect(() => {
		ondirty(cropping && dirty);
		return () => ondirty(false);
	});

	// The generated type wants the rotation every time; sending the current one changes nothing.
	// Only a crop locks the card: turns go on while the previous one is saved.
	async function send(
		change: { rotation?: Rotation; crop?: Corners | null; keepalive?: boolean },
		retry = true
	): Promise<boolean> {
		const locks = 'crop' in change;
		if (locks) busy = true;
		try {
			const { data, error, response } = await api.PATCH('/sides/{side_id}', {
				params: { path: { side_id: side.id } },
				body: {
					rotation: change.rotation ?? (side.rotation as Rotation),
					...('crop' in change ? { crop: change.crop } : {}),
					version: photoVersion
				},
				keepalive: change.keepalive
			});
			if (data) {
				onedited(data);
				return true;
			}
			if (response.status === 409) {
				// A turn is an absolute rotation the person asked for: when another change of the
				// photo (the other side, a suggestion) came first, it is sent again on the new version.
				if (!locks && retry) {
					await onreload();
					return await send(change, false);
				}
				onstale();
			} else toast.error(errorText(error, response));
		} catch {
			toast.error(m.error_unknown());
		} finally {
			if (locks) busy = false;
		}
		return false;
	}

	// A turn shows at once; turns within a second are one save, and one still waiting is saved when
	// the card goes away.
	const turns = new Turns(
		() => side.rotation,
		(rotation, { keepalive }) => send({ rotation, keepalive })
	);
	$effect(() => () => void turns.flush());

	// whether a turn waits to be saved, and a way to save it now
	export const pending = () => turns.pending;
	export const flush = (keepalive = false) => turns.flush(keepalive);

	export function rotate(by: 90 | -90) {
		if (canEdit && !cropping && !busy) turns.turn(by);
	}

	export async function crop() {
		if (canEdit && !cropping && !busy) await startCrop();
	}

	async function startCrop() {
		await turns.flush();
		draft = copy(saved ?? FULL);
		cropping = true;
		cropOwner = me;
	}

	// closing the editor puts the focus back on the button that opened it
	async function closeCrop() {
		cropping = false;
		if (cropOwner === me) cropOwner = null;
		await tick();
		cropButton?.focus();
	}

	async function saveCrop() {
		if (await send({ crop: wanted })) await closeCrop();
	}

	function onkeydown(event: KeyboardEvent) {
		if (
			event.key === 'Escape' &&
			cropping &&
			(cropOwner === me || cropOwner === null) &&
			!busy &&
			!event.defaultPrevented
		) {
			event.preventDefault();
			void closeCrop();
		}
	}
</script>

<svelte:window {onkeydown} />

<section
	bind:this={root}
	tabindex="-1"
	class="grid gap-2 rounded-lg outline-none {fit
		? 'desk:h-full desk:min-h-0 desk:grid-rows-[auto_minmax(0,1fr)_auto]'
		: ''} {active
		? 'ring-2 ring-ring ring-offset-4 ring-offset-background'
		: 'focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-4 focus-visible:ring-offset-background'}"
	aria-label={label}
	aria-current={active ? 'true' : undefined}
	data-testid="{kind}-card"
	onfocusin={() => cropping && (cropOwner = me)}
>
	<div class="flex items-center justify-between gap-2">
		<h2 class="text-lg font-semibold">
			{label}
			{#if active}<span class="sr-only">{m.photopage_side_active()}</span>{/if}
		</h2>
		<span class="text-sm text-muted-foreground" data-testid="{kind}-state">
			{m.photopage_rotation({ degrees: turns.rotation })}
		</span>
	</div>

	{#if cropping}
		<CropEditor
			sideId={side.id}
			bind:corners={draft}
			rotation={side.rotation}
			disabled={busy}
			testid={kind}
		/>
		<div class="flex flex-wrap gap-2">
			<Button disabled={busy || !dirty} onclick={saveCrop}>{m.photopage_crop_save()}</Button>
			<Button variant="outline" disabled={busy} onclick={() => (draft = copy(FULL))}>
				{m.photopage_crop_reset()}
			</Button>
			<Button variant="outline" disabled={busy} onclick={closeCrop}>
				{m.photopage_crop_cancel()}
			</Button>
		</div>
	{:else}
		<SideImage
			sideId={side.id}
			editVersion={side.edit_version}
			rotation={turns.rotation}
			savedRotation={side.rotation}
			alt={m.photopage_image({ side: label })}
			testid="{kind}-preview"
			fill={fit}
		/>
		{#if canEdit}
			<div class="flex flex-wrap gap-2">
				<Button variant="outline" disabled={busy} onclick={() => turns.turn(-90)}>
					<RotateCcwIcon aria-hidden="true" />
					{m.photopage_rotate_left()}
					<span class="sr-only">{label}</span>
				</Button>
				<Button variant="outline" disabled={busy} onclick={() => turns.turn(90)}>
					<RotateCwIcon aria-hidden="true" />
					{m.photopage_rotate_right()}
					<span class="sr-only">{label}</span>
				</Button>
				<Button variant="outline" disabled={busy} onclick={startCrop} bind:ref={cropButton}>
					<CropIcon aria-hidden="true" />
					{m.photopage_crop()}
					<span class="sr-only">{label}</span>
				</Button>
				{#if side.crop_origin === 'unsure'}
					<!-- sending the crop as it is says it is fine -->
					<Button variant="outline" disabled={busy} onclick={() => send({ crop: saved })}>
						{m.photopage_crop_ok()}
						<span class="sr-only">{label}</span>
					</Button>
				{/if}
			</div>
		{/if}
	{/if}
</section>
