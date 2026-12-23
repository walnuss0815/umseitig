<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { untrack } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { api } from '#lib/api/client.js';
	import Field from '#lib/components/Field.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { Label } from '#lib/components/ui/label/index.js';
	import { Switch } from '#lib/components/ui/switch/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import { forgetMapSettings } from '#lib/places/mapSettings.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	let enabled = $state(untrack(() => data.settings?.enabled ?? true));
	let light = $state(untrack(() => data.settings?.light_style ?? ''));
	let dark = $state(untrack(() => data.settings?.dark_style ?? ''));
	let busy = $state(false);
	let error = $state('');

	const switchId = $props.id();

	async function save(event: SubmitEvent) {
		event.preventDefault();
		busy = true;
		error = '';
		try {
			const {
				data: saved,
				error: err,
				response
			} = await api.PUT('/settings/map', {
				body: { enabled, light_style: light.trim(), dark_style: dark.trim() }
			});
			if (saved) {
				forgetMapSettings();
				({ enabled, light_style: light, dark_style: dark } = saved);
				toast.success(m.saved());
			} else error = errorText(err, response);
		} catch {
			error = m.error_unknown();
		} finally {
			busy = false;
		}
	}
</script>

<div class="mx-auto grid max-w-2xl gap-4 p-4">
	<PageTitle title={m.map_settings_title()} />
	<h1 class="text-xl font-semibold">{m.map_settings_title()}</h1>
	<p class="text-sm text-muted-foreground">{m.map_settings_intro()}</p>

	{#if !data.settings}
		<p role="alert" class="py-8 text-center text-muted-foreground">{m.map_load_failed()}</p>
	{:else}
		<Card.Root>
			<Card.Content>
				<form class="grid gap-4" onsubmit={save}>
					<div class="flex min-h-11 items-center gap-3">
						<Switch id={switchId} bind:checked={enabled} />
						<Label for={switchId} class="flex-1">{m.map_enabled()}</Label>
					</div>
					<Field
						label={m.map_light_style()}
						hint={m.map_style_hint()}
						bind:value={light}
						inputmode="url"
						autocomplete="off"
						required
					/>
					<Field
						label={m.map_dark_style()}
						hint={m.map_style_hint()}
						bind:value={dark}
						inputmode="url"
						autocomplete="off"
						required
					/>
					{#if error}
						<p role="alert" class="text-sm text-destructive">{error}</p>
					{/if}
					<Button type="submit" class="justify-self-start" disabled={busy}>{m.save()}</Button>
				</form>
			</Card.Content>
		</Card.Root>
	{/if}
</div>
