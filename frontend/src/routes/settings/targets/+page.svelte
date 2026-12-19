<script lang="ts">
	import { invalidate } from '$app/navigation';
	import { resolve } from '$app/paths';
	import PencilIcon from '@lucide/svelte/icons/pencil';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import Trash2Icon from '@lucide/svelte/icons/trash-2';
	import { toast } from 'svelte-sonner';
	import { api, type TargetOut } from '#lib/api/client.js';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import TargetDialog from '#lib/components/export/TargetDialog.svelte';
	import { Badge } from '#lib/components/ui/badge/index.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { codeText, errorText } from '#lib/errors.js';
	import { checkTarget, type TargetCheck } from '#lib/export/targets.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	let dialog = $state<{ target?: TargetOut } | null>(null);
	let deleting = $state<TargetOut | null>(null);
	// what a connection test said, per target: the result, an error text, or null while it runs
	let checks = $state<Record<string, TargetCheck | string | null>>({});
	let heading = $state<HTMLElement>();
	let deleted = false;

	async function saved() {
		dialog = null;
		checks = {};
		await invalidate('app:targets');
	}

	// the targets whose enabling or disabling is on its way
	let toggling = $state<string[]>([]);

	async function toggle(target: TargetOut) {
		if (toggling.includes(target.id)) return;
		toggling.push(target.id);
		try {
			const { error, response } = await api.PATCH('/targets/{target_id}', {
				params: { path: { target_id: target.id } },
				body: { enabled: !target.enabled }
			});
			if (!response.ok) toast.error(errorText(error, response));
		} catch {
			toast.error(m.error_unknown());
		}
		await invalidate('app:targets');
		toggling = toggling.filter((id) => id !== target.id);
	}

	async function remove(target: TargetOut) {
		try {
			const { error, response } = await api.DELETE('/targets/{target_id}', {
				params: { path: { target_id: target.id } }
			});
			if (!response.ok) toast.error(errorText(error, response));
			else {
				toast.success(m.targets_deleted({ name: target.name }));
				deleted = true;
			}
		} catch {
			toast.error(m.error_unknown());
		}
		deleting = null;
		await invalidate('app:targets');
	}

	async function test(target: TargetOut) {
		checks[target.id] = null;
		checks[target.id] = await checkTarget(target.id);
	}

	function afterClose(event: Event) {
		if (!deleted) return;
		deleted = false;
		event.preventDefault();
		heading?.focus();
	}

	function checkText(result: TargetCheck): { ok: boolean; text: string } {
		const parts = [];
		if (result.ok) parts.push(m.targets_check_ok({ version: result.version ?? '?' }));
		if (result.error) parts.push(codeText(result.error));
		if (result.missing_permissions.length) {
			parts.push(m.targets_check_missing({ permissions: result.missing_permissions.join(', ') }));
		}
		return { ok: result.ok, text: parts.join(' ') || m.error_unknown() };
	}
</script>

<div class="grid gap-4 p-4">
	<div class="grid gap-1">
		<p class="text-sm text-muted-foreground">
			<a href={resolve('/settings')} class="underline-offset-4 hover:underline">
				{m.settings_title()}
			</a>
		</p>
		<div class="flex items-center justify-between gap-2">
			<h1 bind:this={heading} tabindex="-1" class="text-xl font-semibold">
				{m.targets_title()}
			</h1>
			<Button onclick={() => (dialog = {})}>
				<PlusIcon aria-hidden="true" />
				{m.targets_create()}
			</Button>
		</div>
	</div>

	{#if data.failed}
		<p role="alert" class="text-sm text-destructive">{m.targets_load_failed()}</p>
	{:else if data.targets.length === 0}
		<p class="py-8 text-center text-muted-foreground">{m.targets_empty()}</p>
	{:else}
		<ul class="grid gap-3" aria-label={m.targets_title()}>
			{#each data.targets as target (target.id)}
				{@const settings = (target.settings ?? {}) as Record<string, string | undefined>}
				{@const result = checks[target.id]}
				<li class="grid gap-2 rounded-lg border p-3" data-testid="target">
					<div class="flex flex-wrap items-center gap-2">
						<span class="font-medium break-words">{target.name}</span>
						<Badge variant="outline">
							{target.type === 'immich' ? m.targets_type_immich() : m.targets_type_folder()}
						</Badge>
						<Badge variant={target.enabled ? 'default' : 'secondary'}>
							{target.enabled ? m.targets_enabled() : m.targets_disabled()}
						</Badge>
						{#if target.type === 'immich' && target.has_key}
							<Badge variant="outline">{m.targets_key_saved()}</Badge>
						{/if}
					</div>
					<p class="text-sm break-all text-muted-foreground">
						{#if target.type === 'immich'}
							{settings.url}
						{:else}
							{m.targets_folder_info({
								subfolder: settings.subfolder || '/',
								pattern: settings.pattern ?? ''
							})}
						{/if}
					</p>
					{#if target.type === 'immich'}
						<div role="status" class="text-sm">
							{#if result === null}
								<span class="text-muted-foreground">{m.targets_checking()}</span>
							{:else if typeof result === 'string'}
								<span class="text-destructive">{result}</span>
							{:else if result}
								{@const shown = checkText(result)}
								<span class={shown.ok ? '' : 'text-destructive'} data-testid="check-result">
									{shown.text}
								</span>
							{/if}
						</div>
					{/if}
					<div class="flex flex-wrap gap-2">
						{#if target.type === 'immich'}
							<Button
								variant="outline"
								disabled={result === null}
								onclick={() => test(target)}
								aria-label="{m.targets_test()}: {target.name}"
							>
								{m.targets_test()}
							</Button>
						{/if}
						<Button
							variant="outline"
							aria-label="{m.targets_edit()}: {target.name}"
							onclick={() => (dialog = { target })}
						>
							<PencilIcon aria-hidden="true" />
							{m.targets_edit()}
						</Button>
						<Button
							variant="outline"
							aria-label="{target.enabled
								? m.targets_disable()
								: m.targets_enable()}: {target.name}"
							onclick={() => toggle(target)}
						>
							{target.enabled ? m.targets_disable() : m.targets_enable()}
						</Button>
						<Button
							variant="outline"
							aria-label="{m.targets_delete()}: {target.name}"
							onclick={() => (deleting = target)}
						>
							<Trash2Icon aria-hidden="true" />
							{m.targets_delete()}
						</Button>
					</div>
				</li>
			{/each}
		</ul>
	{/if}
</div>

{#if dialog}
	<TargetDialog target={dialog.target} onclose={() => (dialog = null)} onsaved={saved} />
{/if}

<ConfirmDialog
	open={deleting !== null}
	title={m.targets_delete_title({ name: deleting?.name ?? '' })}
	description={m.targets_delete_text()}
	confirm={m.targets_delete()}
	destructive
	onconfirm={() => deleting && remove(deleting)}
	oncancel={() => (deleting = null)}
	oncloseautofocus={afterClose}
/>
