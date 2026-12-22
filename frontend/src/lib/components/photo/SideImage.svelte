<script lang="ts">
	import ImageOffIcon from '@lucide/svelte/icons/image-off';
	import LoaderIcon from '@lucide/svelte/icons/loader-circle';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import { untrack } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import { FAST_DELAYS, PATIENT_DELAYS, waitForPreview } from '#lib/previewPending.js';
	import { fitScale, normalize } from '#lib/photos/rotate.js';

	let {
		sideId,
		editVersion,
		rotation = 0,
		savedRotation = 0,
		alt,
		testid,
		fill = false
	}: {
		sideId: string;
		editVersion: number;
		// what the person wants now, and the rotation the image of `editVersion` has
		rotation?: number;
		savedRotation?: number;
		alt: string;
		testid: string;
		// on a desk screen the image takes the height its card leaves
		fill?: boolean;
	} = $props();

	const url = (id: string, version: number) => `/api/v1/sides/${id}/preview/2048?v=${version}`;

	// The version on screen. A new edit version shows only when its render exists, until then the
	// old picture stays, marked as updating.
	let shown = $state<{ id: string; version: number; rotation: number } | null>(null);
	let failed = $state(false);
	let zoomed = $state(false);

	$effect(() => {
		const id = sideId;
		const version = editVersion;
		const turned = untrack(() => savedRotation);
		// a render the person just asked for with a turn is asked for often; others back off
		const delays = untrack(() =>
			shown?.id === id && shown.rotation !== turned ? FAST_DELAYS : PATIENT_DELAYS
		);
		const controller = new AbortController();
		failed = false;
		void waitForPreview(url(id, version), controller.signal, delays).then((ready) => {
			if (controller.signal.aborted) return;
			if (ready) shown = { id, version, rotation: turned };
			else failed = true;
		});
		return () => controller.abort();
	});

	const current = $derived(shown?.id === sideId ? shown : null);
	const pending = $derived(current?.version !== editVersion && !failed);

	// The picture on screen is turned by CSS until the render with the new rotation is there. A
	// quarter turn is scaled to fit and the frame takes the turned height.
	let innerHeight = $state(0);
	let frameWidth = $state(0);
	let rootHeight = $state(0);
	let image = $state({ width: 0, height: 0 });
	// the same query as the desk variant of layout.css
	const desk = new MediaQuery('(min-width: 1024px) and (min-height: 720px)');
	const fixed = $derived(fill && desk.current);
	const frameMax = $derived(fixed ? rootHeight : innerHeight * 0.75);
	const turn = $derived(current ? normalize(rotation - current.rotation) : 0);
	const scale = $derived(fitScale(image.width, image.height, frameWidth, frameMax, turn));
	const sideways = $derived(turn % 180 !== 0);
	// A fixed frame keeps its height: the picture inside is as high as the frame, so a height taken
	// from the picture would shrink it again and again.
	const frameHeight = $derived(sideways && !fixed ? image.width * scale : undefined);
	const transform = $derived(
		turn
			? `translateY(${((frameHeight ?? image.height) - image.height) / 2}px) rotate(${turn}deg) scale(${scale})`
			: undefined
	);
</script>

<svelte:window bind:innerHeight />

<div
	class="relative overflow-hidden rounded-lg border bg-muted {fill ? 'desk:h-full' : ''}"
	bind:clientHeight={rootHeight}
>
	{#if current}
		<button
			type="button"
			class="block w-full cursor-zoom-in focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none {fill
				? 'desk:h-full'
				: ''}"
			style:height={frameHeight === undefined ? undefined : `${frameHeight}px`}
			aria-label={m.photopage_zoom({ side: alt })}
			bind:clientWidth={frameWidth}
			onclick={() => (zoomed = true)}
		>
			<img
				src={url(current.id, current.version)}
				{alt}
				data-testid={testid}
				data-version={current.version}
				style:transform
				bind:clientWidth={image.width}
				bind:clientHeight={image.height}
				class="mx-auto w-auto max-w-full object-contain {fill
					? 'max-h-[75vh] desk:h-full desk:max-h-full'
					: 'max-h-[75vh]'} {pending ? 'opacity-50' : ''}"
			/>
		</button>
	{:else}
		<div
			class="grid min-h-48 place-items-center gap-1 p-4 text-center text-sm text-muted-foreground"
			data-testid={testid}
		>
			<span class="grid place-items-center gap-1">
				{#if failed}
					<ImageOffIcon class="size-6" aria-hidden="true" />
					{m.photopage_preview_failed()}
				{:else}
					<LoaderIcon class="size-6 animate-spin" aria-hidden="true" />
					{m.preview_pending()}
				{/if}
			</span>
		</div>
	{/if}
	{#if current && pending}
		<p
			role="status"
			data-testid="{testid}-pending"
			class="absolute inset-x-2 top-2 flex items-center justify-center gap-2 rounded-md bg-background/90 p-2 text-sm"
		>
			<LoaderIcon class="size-4 animate-spin" aria-hidden="true" />
			{m.photopage_preview_updating()}
		</p>
	{/if}
	{#if current && failed}
		<p
			role="alert"
			class="absolute inset-x-2 top-2 rounded-md bg-background/90 p-2 text-center text-sm text-destructive"
		>
			{m.photopage_preview_failed()}
		</p>
	{/if}
</div>

{#if current}
	<Dialog.Root bind:open={zoomed}>
		<Dialog.Content class="max-w-[calc(100%-1rem)] sm:max-w-[calc(100%-4rem)]">
			<Dialog.Header>
				<Dialog.Title>{alt}</Dialog.Title>
				<Dialog.Description>{m.photopage_zoom_hint()}</Dialog.Description>
			</Dialog.Header>
			<div class="max-h-[75vh] overflow-auto rounded-md border">
				<img
					src={url(current.id, current.version)}
					{alt}
					data-testid="{testid}-full"
					class="max-w-none"
				/>
			</div>
		</Dialog.Content>
	</Dialog.Root>
{/if}
