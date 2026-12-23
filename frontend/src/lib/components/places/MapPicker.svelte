<script lang="ts">
	import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url';
	import type { Map as MapLibreMap, Marker } from 'maplibre-gl';
	import { mode } from 'mode-watcher';
	import { onMount, untrack } from 'svelte';
	import Field from '#lib/components/Field.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Label } from '#lib/components/ui/label/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import { parseCoordinate, parsePair, placeProblem } from '#lib/photos/fields.js';
	import { createLookup } from '#lib/places/lookup.svelte.js';
	import { loadMapSettings, mapLocale, type PickedPoint } from '#lib/places/mapSettings.js';
	import { pick } from '#lib/places/pick.js';
	import { candidateText } from '#lib/review/format.js';

	// Picks a point: by search, by a click or tap on the map, by the pin, or by typing the
	// coordinates. Without the map (off, no WebGL2, failed to load) only search and coordinates
	// stay. The name changes only when a search result is chosen.
	let {
		latitude,
		longitude,
		name,
		onuse
	}: {
		latitude: string;
		longitude: string;
		name: string;
		onuse: (point: PickedPoint) => void;
	} = $props();

	let lat = $state(untrack(() => latitude));
	let lon = $state(untrack(() => longitude));
	let picked = $state(untrack(() => name));
	let query = $state('');
	let fallback = $state(false);
	let container = $state<HTMLDivElement>();
	let map = $state.raw<MapLibreMap | null>(null);
	let marker: Marker | null = null;
	let styles = $state.raw<{ light: string; dark: string } | null>(null);
	let styled = '';
	let pinned = false;

	const STYLE_TIMEOUT_MS = 15_000;

	const uid = $props.id();
	const lookup = createLookup();
	const found = $derived(lookup.matchesFor(query));
	const keyOf = (c: { source?: string; place_id: number | string }) =>
		`${c.source ?? 'geonames'}:${c.place_id}`;

	const problem = $derived(placeProblem(lat, lon));
	// [longitude, latitude] of the pin; none while the fields are empty or wrong
	const point = $derived.by((): [number, number] | null => {
		const la = parseCoordinate(lat);
		const lo = parseCoordinate(lon);
		return problem === null && la !== null && lo !== null ? [lo, la] : null;
	});
	const style = $derived(styles && (mode.current === 'dark' ? styles.dark : styles.light));

	const round = (degrees: number) => String(+degrees.toFixed(6));
	function setPoint({ lat: la, lng }: { lat: number; lng: number }) {
		lat = round(la);
		lon = round(lng);
	}

	function search(event: Event & { currentTarget: HTMLInputElement }) {
		query = event.currentTarget.value;
		const pair = parsePair(query);
		if (pair) {
			lookup.clear();
			lat = String(pair.latitude);
			lon = String(pair.longitude);
		} else lookup.input(query);
	}

	function choose(key: string) {
		const candidate = found.find((c) => keyOf(c) === key);
		if (!candidate) return;
		const next = pick(picked, candidate);
		picked = next.name;
		lat = next.latitude;
		lon = next.longitude;
		lookup.clear();
	}

	function use() {
		if (point) onuse({ name: picked, latitude: String(point[1]), longitude: String(point[0]) });
	}

	// the pin follows the fields; the view follows the pin when it leaves the view
	$effect(() => {
		if (!map || !marker) return;
		if (!point) {
			marker.remove();
			pinned = false;
			return;
		}
		marker.setLngLat(point);
		// adding it again would drop the focus of a pin that is moved by the keys
		if (!pinned) marker.addTo(map);
		pinned = true;
		if (!map.getBounds().contains(point))
			map.easeTo({ center: point, zoom: Math.max(map.getZoom(), 10) });
	});

	$effect(() => {
		if (map && style && style !== styled) {
			styled = style;
			map.setStyle(style);
		}
	});

	onMount(() => {
		let gone = false;
		let timer: ReturnType<typeof setTimeout> | undefined;
		const stop = () => {
			clearTimeout(timer);
			map?.remove();
			map = null;
			marker = null;
		};

		async function start() {
			const settings = await loadMapSettings();
			if (settings?.enabled !== true || !document.createElement('canvas').getContext('webgl2'))
				return (fallback = true);
			try {
				const maplibre = await import('maplibre-gl');
				maplibre.setWorkerUrl(workerUrl);
				await import('maplibre-gl/dist/maplibre-gl.css');
				if (gone || !container) return;
				styles = { light: settings.light_style, dark: settings.dark_style };
				styled = mode.current === 'dark' ? settings.dark_style : settings.light_style;
				const at = untrack(() => point);
				const next = new maplibre.Map({
					container,
					style: styled,
					center: at ?? [10, 50],
					zoom: at ? 12 : 3,
					cooperativeGestures: matchMedia('(pointer: coarse)').matches,
					locale: mapLocale()
				});
				// only a style that cannot be loaded takes the map away; a tile, glyph or sprite that
				// fails leaves it, as a slow or partly broken tile server is still a map
				let styleLoaded = false;
				const giveUp = (reason: unknown) => {
					if (gone || styleLoaded) return;
					console.warn('Map picker: the map style failed, only search remains.', reason);
					stop();
					fallback = true;
				};
				next.once('style.load', () => {
					styleLoaded = true;
					clearTimeout(timer);
				});
				timer = setTimeout(() => giveUp('no style after 15 s'), STYLE_TIMEOUT_MS);
				next.on('error', (event) => giveUp(event.error));
				next.on('click', (event) => setPoint(event.lngLat.wrap()));
				const pin = new maplibre.Marker({ draggable: true });
				const element = pin.getElement();
				element.setAttribute('aria-label', m.map_pin());
				// the pin is 27 × 41 px: transparent padding makes it a 45 px target; none at the bottom,
				// as the tip sits on the bottom edge
				element.style.boxSizing = 'content-box';
				element.style.padding = '4px 9px 0';
				pin.on('dragend', () => setPoint(pin.getLngLat().wrap()));
				marker = pin;
				map = next;
			} catch (error) {
				console.warn('Map picker: the map could not be started, only search remains.', error);
				stop();
				fallback = true;
			}
		}

		void start();
		return () => {
			gone = true;
			lookup.clear();
			stop();
		};
	});
</script>

<div class="grid gap-3">
	<div class="grid gap-2">
		<Label for="{uid}-search">{m.map_search()}</Label>
		<Input id="{uid}-search" autocomplete="off" maxlength={200} value={query} oninput={search} />
		{#if found.length > 0}
			<ul class="grid max-h-40 gap-1 overflow-y-auto" aria-label={m.place_field_matches()}>
				{#each found as candidate (keyOf(candidate))}
					<li>
						<Button
							variant="outline"
							class="h-auto min-h-11 w-full justify-start py-1 text-left whitespace-normal md:min-h-8"
							onclick={() => choose(keyOf(candidate))}
						>
							{candidateText(candidate)}
						</Button>
					</li>
				{/each}
			</ul>
		{/if}
	</div>
	<!-- present from the start, so that the note is announced when it appears -->
	<div role="status">
		{#if fallback}
			<p class="text-sm text-muted-foreground">{m.map_unavailable()}</p>
		{/if}
	</div>
	{#if !fallback}
		<div
			bind:this={container}
			class="h-56 w-full overflow-hidden rounded-lg bg-muted sm:h-64"
		></div>
	{/if}
	<div class="grid grid-cols-2 gap-2">
		<Field
			label={m.photopage_latitude()}
			bind:value={lat}
			inputmode="decimal"
			autocomplete="off"
			aria-invalid={problem !== null}
		/>
		<Field
			label={m.photopage_longitude()}
			bind:value={lon}
			inputmode="decimal"
			autocomplete="off"
			aria-invalid={problem !== null}
		/>
	</div>
	{#if problem}
		<p role="alert" class="text-sm text-destructive">
			{problem === 'pair' ? m.bulk_place_pair() : m.bulk_place_range()}
		</p>
	{/if}
	<Button type="button" disabled={!point} onclick={use}>{m.map_use_point()}</Button>
</div>
