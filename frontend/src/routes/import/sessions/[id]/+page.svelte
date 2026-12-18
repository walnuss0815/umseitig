<script lang="ts">
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import TriangleAlertIcon from '@lucide/svelte/icons/triangle-alert';
	import { api, type SessionOut } from '#lib/api/client.js';
	import AddBackButton from '#lib/components/import/AddBackButton.svelte';
	import PairCard from '#lib/components/import/PairCard.svelte';
	import SidePreview from '#lib/components/import/SidePreview.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { errorText } from '#lib/errors.js';
	import { shouldAskToStop } from '#lib/import/idle.js';
	import { sessionStateText, warningText } from '#lib/import/labels.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	const POLL_MS = 2000;

	let { data }: PageProps = $props();

	let session = $state<SessionOut | null>(null);
	let error = $state('');
	let askToStop = $state(false);
	let busy = $state(false);

	const canStop = $derived(
		session?.state === 'active' &&
			(data.user?.role === 'admin' || data.user?.id === session.owner.id)
	);
	const photoCount = $derived(
		session?.loads.reduce((sum, load) => sum + load.pairs.length, 0) ?? 0
	);
	const statusText = $derived(
		session
			? m.session_status({
					count: photoCount,
					state: sessionStateText(session.state),
					pending: session.pending_files
				})
			: ''
	);
	const warningCount = $derived(
		session?.loads.reduce((sum, load) => sum + load.warnings.length, 0) ?? 0
	);
	const warningsText = $derived(
		warningCount > 0 ? m.session_warnings_status({ count: warningCount }) : ''
	);

	// Idle bookkeeping lives outside $state: it is only read inside poll responses.
	let askedFor: string | null = null;

	function update(next: SessionOut, response: Response) {
		session = next;
		error = '';
		const activity = next.last_file_at ?? next.started_at;
		if (activity !== askedFor) askedFor = null;
		const header = response.headers.get('Date');
		const now = header ? new Date(header) : new Date();
		const last = next.last_file_at ? new Date(next.last_file_at) : null;
		const owner = data.user?.role === 'admin' || data.user?.id === next.owner.id;
		if (
			owner &&
			next.state === 'active' &&
			shouldAskToStop(last, new Date(next.started_at), now, askedFor !== null)
		) {
			askedFor = activity;
			askToStop = true;
		}
	}

	$effect(() => {
		const id = page.params.id ?? '';
		let timer: ReturnType<typeof setTimeout> | undefined;
		let gone = false;
		let busyPolling = false;
		let closed = false;

		function schedule() {
			clearTimeout(timer);
			if (!gone && !closed && document.visibilityState === 'visible') {
				timer = setTimeout(() => void poll(), POLL_MS);
			}
		}

		async function poll() {
			if (busyPolling || gone) return;
			busyPolling = true;
			clearTimeout(timer);
			try {
				const {
					data: next,
					error: err,
					response
				} = await api.GET('/sessions/{session_id}', {
					params: { path: { session_id: id } }
				});
				if (gone) return;
				if (next) {
					update(next, response);
					closed = next.state === 'closed';
				} else {
					error = errorText(err, response);
				}
			} catch {
				if (!gone) error = m.error_unknown();
			} finally {
				busyPolling = false;
			}
			schedule();
		}

		function onVisibility() {
			if (document.visibilityState === 'visible') void poll();
			else clearTimeout(timer);
		}

		session = null;
		askedFor = null;
		askToStop = false;
		document.addEventListener('visibilitychange', onVisibility);
		void poll();
		return () => {
			gone = true;
			clearTimeout(timer);
			document.removeEventListener('visibilitychange', onVisibility);
		};
	});

	async function reload() {
		if (!session) return;
		const { data: next, response } = await api.GET('/sessions/{session_id}', {
			params: { path: { session_id: session.id } }
		});
		if (next) update(next, response);
	}

	async function stop() {
		if (!session) return;
		busy = true;
		askToStop = false;
		try {
			const {
				data: next,
				error: err,
				response
			} = await api.POST('/sessions/{session_id}/stop', {
				params: { path: { session_id: session.id } }
			});
			if (next) update(next, response);
			else error = errorText(err, response);
		} catch {
			error = m.error_unknown();
		} finally {
			busy = false;
		}
	}
</script>

<div class="mx-auto grid max-w-4xl gap-6 p-4">
	<!-- Both regions stay in the DOM so screen readers announce text changes; the text only changes with the values. -->
	<p role="status" class="sr-only">{statusText}</p>
	<p role="alert" class="sr-only">{warningsText}</p>
	{#if session === null}
		{#if error}
			<p role="alert" class="text-sm text-destructive">{error}</p>
		{:else}
			<p class="text-muted-foreground">{m.session_loading()}</p>
		{/if}
	{:else}
		<div class="flex flex-wrap items-start justify-between gap-2">
			<div class="grid min-w-0 gap-1">
				<p class="text-sm text-muted-foreground">
					<a href={resolve('/import')} class="underline-offset-4 hover:underline">
						{m.import_title()}
					</a>
					/ {m.session_title()}
				</p>
				<h1 class="text-xl font-semibold break-words">{session.album?.name ?? ''}</h1>
			</div>
			{#if canStop}
				<Button class="h-11 px-4" disabled={busy} onclick={stop}>{m.session_stop()}</Button>
			{/if}
			{#if session.state === 'checking'}
				<Button class="h-11 px-4" href={resolve('/import/check')}>{m.check_title()}</Button>
			{/if}
		</div>

		{#if error}
			<p role="alert" class="text-sm text-destructive">{error}</p>
		{/if}

		{#if session.folder_error}
			<div
				role="alert"
				class="flex items-start gap-2 rounded-lg border border-destructive p-3 text-sm"
			>
				<TriangleAlertIcon class="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
				<p class="break-words">{session.folder_error}</p>
			</div>
		{/if}

		<dl class="grid grid-cols-2 gap-x-4 gap-y-2 text-sm sm:grid-cols-4">
			<div>
				<dt class="text-muted-foreground">{m.session_state()}</dt>
				<dd class="font-medium" data-testid="session-state">{sessionStateText(session.state)}</dd>
			</div>
			<div>
				<dt class="text-muted-foreground">{m.session_photos()}</dt>
				<dd class="font-medium" data-testid="photo-count">{photoCount}</dd>
			</div>
			<div>
				<dt class="text-muted-foreground">{m.session_pending()}</dt>
				<dd class="font-medium" data-testid="pending-count">{session.pending_files}</dd>
			</div>
			<div>
				<dt class="text-muted-foreground">{m.session_owner()}</dt>
				<dd class="font-medium break-words">{session.owner.display_name}</dd>
			</div>
		</dl>

		{#if session.state === 'active'}
			<p class="text-sm text-muted-foreground">{m.session_listening_hint()}</p>
		{/if}

		{#if session.envelope.length > 0}
			<section class="grid gap-2" aria-labelledby="envelope-title">
				<h2 id="envelope-title" class="text-lg font-semibold">{m.session_envelope()}</h2>
				<div class="grid max-w-xs grid-cols-1 gap-2">
					{#each session.envelope as side (side.id)}
						<SidePreview {side} size="400" alt="{m.session_envelope()} {side.file_name}" />
					{/each}
				</div>
			</section>
		{/if}

		{#if session.failed_files.length > 0}
			<section class="grid gap-2" aria-labelledby="failed-title">
				<h2 id="failed-title" class="text-lg font-semibold">{m.session_failed_files()}</h2>
				<ul class="list-inside list-disc text-sm break-words">
					{#each session.failed_files as file (file.id)}
						<li>{file.name}{file.error ? `: ${file.error}` : ''}</li>
					{/each}
				</ul>
			</section>
		{/if}

		{#each session.loads as load (load.number)}
			<section class="grid gap-3" aria-labelledby="load-{load.number}">
				<h2 id="load-{load.number}" class="text-lg font-semibold">
					{m.session_load({ number: load.number })}
					{#if !load.closed}
						<span class="text-sm font-normal text-muted-foreground">
							({m.session_load_open()})
						</span>
					{/if}
				</h2>

				{#if load.warnings.length > 0}
					<div class="grid gap-1 rounded-lg border border-amber-500 p-3 text-sm">
						<p class="flex items-center gap-2 font-medium">
							<TriangleAlertIcon class="size-4" aria-hidden="true" />
							{m.session_warnings()}
						</p>
						<ul class="list-inside list-disc">
							{#each load.warnings as warning, index (index)}
								<li>{warningText(warning.code)}</li>
							{/each}
						</ul>
					</div>
				{/if}

				{#if load.pairs.length > 0}
					<ul class="grid grid-cols-1 gap-3 min-[480px]:grid-cols-2">
						{#each load.pairs as pair (pair.photo_id)}
							<li data-testid="pair">
								<PairCard {pair}>
									{#snippet actions()}
										{#if load.closed}
											<AddBackButton
												photoId={pair.photo_id}
												version={pair.version}
												onDone={reload}
											/>
										{/if}
									{/snippet}
								</PairCard>
							</li>
						{/each}
					</ul>
				{/if}

				{#if load.waiting_backs.length > 0}
					<h3 class="font-medium">{m.session_waiting_backs()}</h3>
					<ul class="grid grid-cols-2 gap-3 min-[480px]:grid-cols-4">
						{#each load.waiting_backs as side (side.id)}
							<li class="grid gap-1">
								<SidePreview
									{side}
									size="400"
									alt={m.session_pair_back({ file: side.file_name })}
								/>
								<span class="truncate text-xs text-muted-foreground">{side.file_name}</span>
							</li>
						{/each}
					</ul>
				{/if}
			</section>
		{:else}
			<p class="text-sm text-muted-foreground">{m.session_no_photos()}</p>
		{/each}
	{/if}
</div>

<Dialog.Root bind:open={askToStop}>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>{m.idle_title()}</Dialog.Title>
			<Dialog.Description>{m.idle_text()}</Dialog.Description>
		</Dialog.Header>
		<Dialog.Footer>
			<Button variant="outline" onclick={() => (askToStop = false)}>{m.idle_keep()}</Button>
			<Button disabled={busy} onclick={stop}>{m.idle_stop()}</Button>
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>
