<script lang="ts">
	import ImageOffIcon from '@lucide/svelte/icons/image-off';
	import LoaderIcon from '@lucide/svelte/icons/loader-circle';
	import { m } from '#lib/paraglide/messages.js';
	import {
		BIG_STEP,
		STEP,
		cornerName,
		fromView,
		loupeAt,
		moveCorner,
		nudgeInView,
		pointAt,
		toView,
		type Corners
	} from '#lib/photos/crop.js';
	import { PATIENT_DELAYS, waitForRaw } from '#lib/previewPending.js';

	let {
		sideId,
		corners = $bindable(),
		rotation,
		disabled = false,
		testid
	}: {
		sideId: string;
		corners: Corners;
		rotation: number;
		disabled?: boolean;
		testid: string;
	} = $props();

	// a round loupe next to the corner that is dragged or focused
	const ZOOM = 3;
	const LOUPE = 128;

	const hintId = $props.id();
	const raw = $derived(`/api/v1/sides/${sideId}/raw`);

	// The upright image the corners refer to. Its render may still be queued.
	let status = $state<'loading' | 'ready' | 'failed'>('loading');
	$effect(() => {
		const url = raw;
		const controller = new AbortController();
		status = 'loading';
		void waitForRaw(url, controller.signal, PATIENT_DELAYS).then((ready) => {
			if (!controller.signal.aborted) status = ready ? 'ready' : 'failed';
		});
		return () => controller.abort();
	});

	// In the order of the corners: the first is the top-left of the result.
	const names = [
		() => m.photopage_crop_top_left(),
		() => m.photopage_crop_top_right(),
		() => m.photopage_crop_bottom_right(),
		() => m.photopage_crop_bottom_left()
	];

	let box = $state<HTMLElement | null>(null);
	let boxSize = $state({ width: 0, height: 0 });
	let dragging = $state<number | null>(null);
	let loupe = $state<number | null>(null);
	let announcement = $state('');

	// The image is shown turned to the side's rotation; the corners stay those of the unrotated one.
	let natural = $state({ width: 0, height: 0 });
	const sideways = $derived(rotation % 180 !== 0);
	const seen = $derived(
		sideways
			? { width: natural.height, height: natural.width }
			: { width: natural.width, height: natural.height }
	);
	const ratio = $derived(seen.height ? seen.width / seen.height : 1);
	const view = $derived(corners.map((corner) => toView(corner, rotation)));

	const loupePlace = $derived(loupe === null ? null : loupeAt(view[loupe], boxSize, ZOOM, LOUPE));
	const imageStyle = $derived(
		`width: ${sideways ? 100 / ratio : 100}%; height: ${sideways ? 100 * ratio : 100}%; rotate: ${rotation}deg`
	);

	const percent = (value: number) => Math.round(value * 100);
	function announce(index: number) {
		const [x, y] = view[index];
		announcement = m.photopage_crop_position({
			n: cornerName(index, rotation) + 1,
			x: percent(x),
			y: percent(y)
		});
	}

	function start(event: PointerEvent, index: number) {
		if (disabled) return;
		(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
		dragging = index;
		loupe = index;
	}

	function drag(event: PointerEvent, index: number) {
		if (dragging !== index || !box) return;
		corners = moveCorner(
			corners,
			index,
			fromView(pointAt(event.clientX, event.clientY, box.getBoundingClientRect()), rotation)
		);
	}

	function stop() {
		dragging = null;
		loupe = null;
	}

	function key(event: KeyboardEvent, index: number) {
		const step = event.shiftKey ? BIG_STEP : STEP;
		const delta = {
			ArrowLeft: [-step, 0],
			ArrowRight: [step, 0],
			ArrowUp: [0, -step],
			ArrowDown: [0, step]
		}[event.key];
		if (!delta || disabled) return;
		event.preventDefault();
		loupe = index;
		corners = nudgeInView(corners, index, delta[0], delta[1], rotation);
		announce(index);
	}

	// everything outside the quad is dimmed
	const quad = $derived(view.map(([x, y]) => `${x} ${y}`).join(' L'));
	const outline = $derived(`M0 0H1V1H0Z M${quad}Z`);
</script>

{#if status === 'ready'}
	<div class="grid gap-2">
		<p id={hintId} class="text-sm text-muted-foreground">{m.photopage_crop_hint()}</p>
		<!-- room for the handles, half of which stick out of the image -->
		<div class="p-6">
			<div
				bind:this={box}
				bind:clientWidth={boxSize.width}
				bind:clientHeight={boxSize.height}
				data-testid="{testid}-box"
				class="relative mx-auto touch-none select-none"
				style="aspect-ratio: {ratio}; width: min(100%, calc(70vh * {ratio}){seen.width
					? `, ${seen.width}px`
					: ''})"
			>
				<img
					src={raw}
					alt=""
					data-testid="{testid}-raw"
					draggable="false"
					bind:naturalWidth={natural.width}
					bind:naturalHeight={natural.height}
					class="absolute top-1/2 left-1/2 max-w-none -translate-x-1/2 -translate-y-1/2"
					style={imageStyle}
				/>
				<svg
					class="pointer-events-none absolute inset-0 size-full"
					viewBox="0 0 1 1"
					preserveAspectRatio="none"
					aria-hidden="true"
				>
					<path d={outline} fill-rule="evenodd" fill="black" fill-opacity="0.45" />
					<path
						d="M{quad}Z"
						fill="none"
						stroke="white"
						stroke-width="2"
						vector-effect="non-scaling-stroke"
					/>
				</svg>
				{#each view as [x, y], index (index)}
					<button
						type="button"
						{disabled}
						data-testid="{testid}-handle-{index}"
						aria-label={m.photopage_crop_corner({
							n: cornerName(index, rotation) + 1,
							name: names[cornerName(index, rotation)]()
						})}
						aria-describedby={hintId}
						class="absolute grid size-11 -translate-x-1/2 -translate-y-1/2 touch-none scroll-mt-20 place-items-center rounded-full outline-none focus-visible:ring-3 focus-visible:ring-ring {dragging ===
						index
							? 'cursor-grabbing'
							: 'cursor-grab'}"
						style="left: {x * 100}%; top: {y * 100}%"
						onpointerdown={(event) => start(event, index)}
						onpointermove={(event) => drag(event, index)}
						onpointerup={stop}
						onpointercancel={stop}
						onfocus={() => (loupe = index)}
						onblur={() => (loupe = null)}
						onkeydown={(event) => key(event, index)}
					>
						<span class="size-5 rounded-full border-2 border-white bg-primary shadow-md"></span>
					</button>
				{/each}
				{#if loupePlace}
					<div
						data-testid="{testid}-loupe"
						aria-hidden="true"
						class="pointer-events-none absolute z-10 overflow-hidden rounded-full border-2 border-white bg-muted shadow-lg"
						style="left: {loupePlace.left}px; top: {loupePlace.top}px; width: {LOUPE}px; height: {LOUPE}px"
					>
						<div
							class="absolute"
							style="left: {loupePlace.shiftX}px; top: {loupePlace.shiftY}px; width: {boxSize.width *
								ZOOM}px; height: {boxSize.height * ZOOM}px"
						>
							<img
								src={raw}
								alt=""
								draggable="false"
								class="absolute top-1/2 left-1/2 max-w-none -translate-x-1/2 -translate-y-1/2"
								style={imageStyle}
							/>
						</div>
						<span
							class="absolute top-1/2 left-1/2 h-px w-4 -translate-x-1/2 bg-white shadow-[0_0_0_1px_black]"
						></span>
						<span
							class="absolute top-1/2 left-1/2 h-4 w-px -translate-y-1/2 bg-white shadow-[0_0_0_1px_black]"
						></span>
					</div>
				{/if}
			</div>
		</div>
		<p class="sr-only" role="status">{announcement}</p>
	</div>
{:else}
	<div
		class="grid min-h-48 place-items-center rounded-lg border bg-muted p-4 text-center text-sm text-muted-foreground"
		role="status"
	>
		<span class="grid place-items-center gap-1">
			{#if status === 'failed'}
				<ImageOffIcon class="size-6" aria-hidden="true" />
				{m.photopage_preview_failed()}
			{:else}
				<LoaderIcon class="size-6 animate-spin" aria-hidden="true" />
				{m.preview_pending()}
			{/if}
		</span>
	</div>
{/if}
