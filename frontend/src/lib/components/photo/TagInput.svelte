<script lang="ts">
	import XIcon from '@lucide/svelte/icons/x';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Label } from '#lib/components/ui/label/index.js';
	import { m } from '#lib/paraglide/messages.js';

	let {
		tags = $bindable(),
		text = $bindable(''),
		known,
		label,
		readonly = false,
		create = true
	}: {
		tags: string[];
		// what is typed and not yet added
		text?: string;
		known: string[];
		label: string;
		readonly?: boolean;
		// whether a name that is not in `known` can be added
		create?: boolean;
	} = $props();

	const id = $props.id();
	const key = (name: string) => name.trim().toLowerCase();

	let open = $state(false);
	let active = $state(-1);

	const query = $derived(key(text));
	const taken = (name: string) => tags.some((tag) => key(tag) === key(name));
	const options = $derived.by(() => {
		const found = known
			.filter((name) => !taken(name) && key(name).includes(query))
			.slice(0, 8)
			.map((name) => ({ name, create: false }));
		const exists = known.some((name) => key(name) === query) || taken(text);
		return create && query && !exists ? [...found, { name: text.trim(), create: true }] : found;
	});

	function add(name: string) {
		const clean = name.trim();
		// a name that exists in another spelling keeps that spelling
		const spelled = known.find((other) => key(other) === key(clean)) ?? clean;
		if (clean && !taken(clean) && (create || known.some((other) => key(other) === key(clean))))
			tags = [...tags, spelled];
		text = '';
		active = -1;
	}

	function onkeydown(event: KeyboardEvent) {
		if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
			if (options.length === 0) return;
			event.preventDefault();
			open = true;
			const step = event.key === 'ArrowDown' ? 1 : -1;
			active = (active + step + options.length) % options.length;
		} else if (event.key === 'Enter') {
			if (!text.trim()) return; // an empty field lets Enter submit the form
			event.preventDefault();
			add(options[active]?.name ?? text);
		} else if (event.key === 'Escape' && open) {
			event.stopPropagation();
			open = false;
			active = -1;
		}
	}
</script>

<div class="grid gap-2">
	<Label for={readonly ? undefined : id}>{label}</Label>
	{#if tags.length > 0}
		<ul class="flex flex-wrap gap-2" aria-label={label}>
			{#each tags as tag (tag)}
				<li
					class="inline-flex min-h-8 items-center rounded-full border bg-secondary pl-3 text-sm text-secondary-foreground {readonly
						? 'pr-3'
						: ''}"
				>
					{tag}
					{#if !readonly}
						<button
							type="button"
							class="grid size-11 place-items-center rounded-full focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none md:size-8"
							aria-label={m.photopage_tag_remove({ name: tag })}
							onclick={() => (tags = tags.filter((other) => other !== tag))}
						>
							<XIcon class="size-4" aria-hidden="true" />
						</button>
					{/if}
				</li>
			{/each}
		</ul>
	{:else if readonly}
		<p class="text-sm text-muted-foreground">{m.photopage_none()}</p>
	{/if}
	{#if !readonly}
		<div class="relative">
			<Input
				{id}
				role="combobox"
				autocomplete="off"
				aria-expanded={open && options.length > 0}
				aria-controls="{id}-list"
				aria-autocomplete="list"
				aria-activedescendant={active >= 0 ? `${id}-option-${active}` : undefined}
				placeholder={m.photopage_tags_placeholder()}
				bind:value={text}
				oninput={() => {
					open = true;
					active = -1;
				}}
				onfocus={() => (open = true)}
				onblur={() => {
					open = false;
					active = -1;
				}}
				{onkeydown}
			/>
			{#if open && options.length > 0}
				<ul
					id="{id}-list"
					role="listbox"
					aria-label={label}
					class="absolute z-20 mt-1 max-h-60 w-full overflow-auto rounded-lg border bg-popover p-1 text-popover-foreground shadow-md"
				>
					{#each options as option, index (option.name + option.create)}
						<!-- the keyboard works on the input; options only need the pointer -->
						<!-- svelte-ignore a11y_click_events_have_key_events -->
						<li
							id="{id}-option-{index}"
							role="option"
							aria-selected={index === active}
							class="flex min-h-11 cursor-pointer items-center rounded-md px-2 text-sm md:min-h-8 {index ===
							active
								? 'bg-muted'
								: 'hover:bg-muted'}"
							onmousedown={(event) => event.preventDefault()}
							onclick={() => add(option.name)}
						>
							{option.create ? m.photopage_tag_create({ name: option.name }) : option.name}
						</li>
					{/each}
				</ul>
			{/if}
		</div>
	{/if}
</div>
