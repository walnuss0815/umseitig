<script lang="ts">
	import type { Snippet } from 'svelte';
	import { toast } from 'svelte-sonner';
	import type { PairOut } from '#lib/api/client.js';
	import SidePreview from '#lib/components/import/SidePreview.svelte';
	import { addBack } from '#lib/import/addBack.js';
	import { m } from '#lib/paraglide/messages.js';

	// With `onBackAdded` the card takes a dropped file as the back of the photo, unless `busy`.
	let {
		pair,
		actions,
		onBackAdded,
		busy = false
	}: {
		pair: PairOut;
		actions?: Snippet;
		onBackAdded?: () => void | Promise<void>;
		busy?: boolean;
	} = $props();

	let dragging = $state(false);
	let sending = false;
	// dragenter and dragleave come in pairs per element; relatedTarget is null in Safari
	let depth = 0;

	const hasFiles = (event: DragEvent) => event.dataTransfer?.types.includes('Files') ?? false;

	function enter(event: DragEvent) {
		if (!hasFiles(event)) return;
		event.preventDefault();
		depth += 1;
		dragging = true;
	}

	// dragover repeats while the pointer stays, so it also repairs a highlight that was reset too early
	function over(event: DragEvent) {
		if (!hasFiles(event)) return;
		event.preventDefault();
		depth = Math.max(depth, 1);
		dragging = true;
	}

	function leave() {
		depth = Math.max(0, depth - 1);
		if (depth === 0) dragging = false;
	}

	function reset() {
		depth = 0;
		dragging = false;
	}

	// A drag can end without a dragleave here: dropped elsewhere, cancelled, left the window or the
	// element it entered was removed. The window is only listened to while the card is highlighted.
	$effect(() => {
		if (!dragging) return;
		const outside = (event: DragEvent) => {
			const { clientX: x, clientY: y } = event;
			if (x <= 0 || y <= 0 || x >= innerWidth || y >= innerHeight) reset();
		};
		window.addEventListener('drop', reset);
		window.addEventListener('dragend', reset);
		window.addEventListener('dragleave', outside);
		return () => {
			window.removeEventListener('drop', reset);
			window.removeEventListener('dragend', reset);
			window.removeEventListener('dragleave', outside);
		};
	});

	// The card shows another photo or back now.
	const stamp = $derived(`${pair.photo_id}:${pair.version}`);
	$effect(() => {
		void stamp;
		reset();
	});

	async function drop(event: DragEvent) {
		if (!hasFiles(event)) return;
		event.preventDefault();
		reset();
		const files = Array.from(event.dataTransfer?.files ?? []);
		if (files.length !== 1) {
			toast.error(m.drop_one_file());
			return;
		}
		if (busy || sending) {
			toast.error(m.drop_busy());
			return;
		}
		sending = true;
		await addBack(pair.photo_id, pair.version, files[0]);
		sending = false;
		await onBackAdded?.();
	}
</script>

<div
	class="relative grid gap-2 rounded-lg border p-2 {dragging ? 'border-primary bg-muted' : ''}"
	data-drop-target={onBackAdded ? '' : undefined}
	ondragenter={onBackAdded ? enter : undefined}
	ondragover={onBackAdded ? over : undefined}
	ondragleave={onBackAdded ? leave : undefined}
	ondrop={onBackAdded ? drop : undefined}
	role="presentation"
>
	<div class="grid grid-cols-2 gap-2">
		<figure class="grid min-w-0 gap-1">
			<SidePreview
				side={pair.front}
				size="400"
				alt={m.session_pair_front({ file: pair.front.file_name })}
			/>
			<figcaption class="truncate text-xs text-muted-foreground">{pair.front.file_name}</figcaption>
		</figure>
		<figure class="grid min-w-0 gap-1">
			<SidePreview
				side={pair.back}
				size="400"
				alt={pair.back
					? m.session_pair_back({ file: pair.back.file_name })
					: m.session_back_missing()}
			/>
			<figcaption class="truncate text-xs text-muted-foreground">
				{pair.back?.file_name ?? ''}
			</figcaption>
		</figure>
	</div>
	{@render actions?.()}
	{#if dragging}
		<p
			class="pointer-events-none absolute inset-0 grid place-items-center rounded-lg border-2 border-dashed border-primary bg-background/80 p-2 text-center font-medium"
		>
			{m.drop_here()}
		</p>
	{/if}
</div>
