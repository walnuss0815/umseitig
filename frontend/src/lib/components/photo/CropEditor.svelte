<script lang="ts">
	import ImageOffIcon from '@lucide/svelte/icons/image-off';
	import LoaderIcon from '@lucide/svelte/icons/loader-circle';
	import { m } from '#lib/paraglide/messages.js';
	import {
		BIG_STEP,
		STEP,
		moveCorner,
		nudgeCorner,
		pointAt,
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
	let dragging = $state<number | null>(null);
	let announcement = $state('');

	const percent = (value: number) => Math.round(value * 100);
	function announce(index: number) {
		const [x, y] = corners[index];
		announcement = m.photopage_crop_position({ n: index + 1, x: percent(x), y: percent(y) });
	}

	function start(event: PointerEvent, index: number) {
		if (disabled) return;
		(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
		dragging = index;
	}

	function drag(event: PointerEvent, index: number) {
		if (dragging !== index || !box) return;
		corners = moveCorner(
			corners,
			index,
			pointAt(event.clientX, event.clientY, box.getBoundingClientRect())
		);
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
		corners = nudgeCorner(corners, index, delta[0], delta[1]);
		announce(index);
	}

	// everything outside the quad is dimmed
	const outline = $derived(`M0 0H1V1H0Z M${corners.map(([x, y]) => `${x} ${y}`).join(' L')}Z`);
</script>

{#if status === 'ready'}
	<div class="grid gap-2">
		<p id={hintId} class="text-sm text-muted-foreground">{m.photopage_crop_hint()}</p>
		{#if rotation !== 0}
			<p class="text-sm text-muted-foreground" data-testid="{testid}-unrotated">
				{m.photopage_crop_unrotated({ degrees: rotation })}
			</p>
		{/if}
		<!-- room for the handles, half of which stick out of the image -->
		<div class="p-6">
			<div bind:this={box} class="relative mx-auto w-fit max-w-full touch-none select-none">
				<img
					src={raw}
					alt=""
					data-testid="{testid}-raw"
					draggable="false"
					class="block max-h-[70vh] w-auto max-w-full"
				/>
				<svg
					class="pointer-events-none absolute inset-0 size-full"
					viewBox="0 0 1 1"
					preserveAspectRatio="none"
					aria-hidden="true"
				>
					<path d={outline} fill-rule="evenodd" fill="black" fill-opacity="0.45" />
					<path
						d="M{corners.map(([x, y]) => `${x} ${y}`).join(' L')}Z"
						fill="none"
						stroke="white"
						stroke-width="2"
						vector-effect="non-scaling-stroke"
					/>
				</svg>
				{#each corners as [x, y], index (index)}
					<button
						type="button"
						{disabled}
						data-testid="{testid}-handle-{index}"
						aria-label={m.photopage_crop_corner({ n: index + 1, name: names[index]() })}
						aria-describedby={hintId}
						class="absolute grid size-11 -translate-x-1/2 -translate-y-1/2 touch-none scroll-mt-20 place-items-center rounded-full outline-none focus-visible:ring-3 focus-visible:ring-ring {dragging ===
						index
							? 'cursor-grabbing'
							: 'cursor-grab'}"
						style="left: {x * 100}%; top: {y * 100}%"
						onpointerdown={(event) => start(event, index)}
						onpointermove={(event) => drag(event, index)}
						onpointerup={() => (dragging = null)}
						onpointercancel={() => (dragging = null)}
						onkeydown={(event) => key(event, index)}
					>
						<span class="size-5 rounded-full border-2 border-white bg-primary shadow-md"></span>
					</button>
				{/each}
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
