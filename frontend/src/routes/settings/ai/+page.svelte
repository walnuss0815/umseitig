<script lang="ts">
	import { resolve } from '$app/paths';
	import { untrack } from 'svelte';
	import { toast } from 'svelte-sonner';
	import { api, type AiSettings, type ReaderOut } from '#lib/api/client.js';
	import { canAutoSave, type AiStatus } from '#lib/ai/status.js';
	import ReaderCard from '#lib/components/ai/ReaderCard.svelte';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import Field from '#lib/components/Field.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { Switch } from '#lib/components/ui/switch/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	let readers = $state<ReaderOut[] | null>(untrack(() => data.readers));
	let settings = $state<AiSettings | null>(untrack(() => data.settings));
	let status = $state<AiStatus | null>(null);
	let edge = $state(String(untrack(() => data.settings?.image_long_edge ?? '')));
	let analysing = $state(false);
	let saving = $state(false);

	const enabled = $derived(readers?.filter((reader) => reader.enabled).length ?? 0);
	const switchId = $props.id();

	// The state of the servers changes by itself (downloading, loading, going away): asked every
	// few seconds while the page is open and visible.
	$effect(() => {
		let stopped = false;
		async function poll() {
			if (stopped || document.hidden) return;
			try {
				const { data: next } = await api.GET('/ai/status');
				if (!stopped && next) status = next as unknown as AiStatus;
			} catch {
				// the next round tries again
			}
		}
		void poll();
		const timer = setInterval(() => void poll(), 3000);
		return () => {
			stopped = true;
			clearInterval(timer);
		};
	});

	function update(next: ReaderOut) {
		readers = readers?.map((reader) => (reader.slot === next.slot ? next : reader)) ?? null;
		void api.GET('/ai/status').then(({ data: fresh }) => {
			if (fresh) status = fresh as unknown as AiStatus;
		});
	}

	async function saveSettings(body: { auto_save_dates?: boolean; image_long_edge?: number }) {
		saving = true;
		try {
			const { data: next, error, response } = await api.PUT('/ai/settings', { body });
			if (next) {
				settings = next;
				// a switch saved meanwhile must not take back what is typed in the size field
				if (body.image_long_edge !== undefined) edge = String(next.image_long_edge);
				toast.success(m.saved());
			} else toast.error(errorText(error, response));
		} catch {
			toast.error(m.error_unknown());
		} finally {
			saving = false;
		}
	}

	async function analyseAll() {
		analysing = false;
		try {
			const { data: out, error, response } = await api.POST('/ai/analyse', { body: { all: true } });
			if (out) toast.success(m.ai_analyse_queued({ count: out.queued ?? 0 }));
			else toast.error(errorText(error, response));
		} catch {
			toast.error(m.error_unknown());
		}
	}
</script>

<div class="mx-auto grid max-w-2xl gap-4 p-4">
	<p class="text-sm text-muted-foreground">
		<a href={resolve('/settings')} class="underline-offset-4 hover:underline">
			{m.settings_title()}
		</a>
	</p>
	<h1 class="text-xl font-semibold">{m.ai_title()}</h1>
	<p class="text-sm text-muted-foreground">{m.ai_intro()}</p>

	{#if !readers || !settings}
		<p role="alert" class="py-8 text-center text-muted-foreground">{m.ai_load_failed()}</p>
	{:else}
		{#if status}
			<p class="text-sm text-muted-foreground" data-testid="ai-queue">
				{m.ai_queue(status.queue)}
			</p>
		{/if}

		{#each readers as reader (reader.slot)}
			<ReaderCard
				{reader}
				status={status?.readers.find((s) => s.slot === reader.slot)}
				onupdate={update}
			/>
		{/each}

		<Card.Root data-testid="ai-settings">
			<Card.Header><Card.Title><h2>{m.ai_settings()}</h2></Card.Title></Card.Header>
			<Card.Content class="grid gap-6">
				<form
					class="grid gap-2"
					onsubmit={(event) => {
						event.preventDefault();
						void saveSettings({ image_long_edge: Number(edge) });
					}}
				>
					<Field
						label={m.ai_edge()}
						hint={m.ai_edge_hint()}
						type="text"
						inputmode="numeric"
						bind:value={edge}
					/>
					<Button
						type="submit"
						class="justify-self-start"
						disabled={saving ||
							!/^\d+$/.test(edge) ||
							Number(edge) < 256 ||
							Number(edge) > 8192 ||
							Number(edge) === settings.image_long_edge}
					>
						{m.save()}
					</Button>
				</form>

				<div class="grid gap-2">
					<div class="flex min-h-11 items-center gap-3">
						<Switch
							id={switchId}
							checked={settings.auto_save_dates}
							disabled={saving || (!settings.auto_save_dates && !canAutoSave(enabled))}
							onCheckedChange={(checked: boolean) =>
								void saveSettings({ auto_save_dates: checked })}
							aria-describedby="{switchId}-help"
						/>
						<label for={switchId} class="text-sm font-medium">{m.ai_auto_save()}</label>
					</div>
					{#if !canAutoSave(enabled) && !settings.auto_save_dates}
						<p class="text-sm text-muted-foreground" data-testid="second-reader">
							{m.ai_auto_second()}
						</p>
					{/if}
					<div id="{switchId}-help" class="grid gap-1 text-sm text-muted-foreground">
						<p>{m.ai_auto_text()}</p>
						<ul class="list-disc pl-5">
							<li>{m.ai_auto_c1()}</li>
							<li>{m.ai_auto_c2()}</li>
							<li>{m.ai_auto_c3()}</li>
							<li>{m.ai_auto_c4()}</li>
							<li>{m.ai_auto_c5()}</li>
						</ul>
					</div>
				</div>

				<div class="grid gap-2">
					<p class="text-sm text-muted-foreground">{m.ai_analyse_library_text()}</p>
					<Button
						variant="outline"
						class="justify-self-start"
						onclick={() => (analysing = true)}
						data-testid="analyse-library"
					>
						{m.ai_analyse_library()}
					</Button>
				</div>
			</Card.Content>
		</Card.Root>
	{/if}
</div>

<ConfirmDialog
	open={analysing}
	title={m.ai_analyse_library_title()}
	description={m.ai_analyse_library_confirm()}
	confirm={m.ai_analyse_library()}
	onconfirm={analyseAll}
	oncancel={() => (analysing = false)}
/>
