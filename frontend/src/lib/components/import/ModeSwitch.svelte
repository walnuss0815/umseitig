<script lang="ts">
	import TriangleAlertIcon from '@lucide/svelte/icons/triangle-alert';
	import { toast } from 'svelte-sonner';
	import { api, type SessionOut } from '#lib/api/client.js';
	import ConfirmDialog from '#lib/components/import/ConfirmDialog.svelte';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { errorText } from '#lib/errors.js';
	import type { PairingMode } from '#lib/import/pairingMode.js';
	import { m } from '#lib/paraglide/messages.js';

	// The hint about a scanner that writes one file per side, and in the import check the switch itself.
	let {
		session,
		owner,
		withSelect = false,
		onSwitched
	}: {
		session: SessionOut;
		owner: boolean; // the owner or an admin
		withSelect?: boolean;
		onSwitched: () => void | Promise<void>;
	} = $props();

	const modes = $derived([
		{ value: 'two_page', label: m.import_mode_two_page() },
		{ value: 'scan_order', label: m.import_mode_scan_order() },
		{ value: 'fronts_only', label: m.import_mode_fronts_only() }
	]);

	let choice = $state<string | null>(null);
	let target = $state<PairingMode | null>(null);
	// the title keeps naming the mode while the dialog fades out
	let asked = $state<PairingMode>('scan_order');

	function ask(mode: PairingMode) {
		asked = mode;
		target = mode;
	}
	let busy = $state(false);

	const chosen = $derived(choice ?? session.pairing_mode);
	const canSwitch = $derived(owner && session.state === 'checking');
	const waiting = $derived(session.state === 'active' || session.state === 'stopping');

	async function switchTo(mode: PairingMode) {
		target = null;
		busy = true;
		try {
			const { error, response } = await api.POST('/sessions/{session_id}/mode', {
				params: { path: { session_id: session.id } },
				body: { pairing_mode: mode }
			});
			if (error) toast.error(errorText(error, response));
			else toast.success(m.mode_switched());
		} catch {
			toast.error(m.error_unknown());
		}
		busy = false;
		choice = null;
		await onSwitched();
	}
</script>

{#if session.mode_hint && session.state !== 'closed'}
	<div class="flex flex-wrap items-center gap-2 rounded-lg border border-amber-500 p-3 text-sm">
		<TriangleAlertIcon class="size-4 shrink-0" aria-hidden="true" />
		<p class="min-w-0 flex-1">
			<span>{m.mode_hint()}</span>
			{#if waiting}<span>{m.mode_hint_wait()}</span>{/if}
			{#if !owner}<span>{m.mode_hint_owner()}</span>{/if}
		</p>
		{#if canSwitch}
			<Button class="h-11 px-3" disabled={busy} onclick={() => ask('scan_order')}>
				{m.mode_use_scan_order()}
			</Button>
		{/if}
	</div>
{/if}

{#if withSelect && canSwitch}
	<div class="flex flex-wrap items-end gap-2">
		<div class="min-w-48 flex-1">
			<OptionSelect
				label={m.import_mode()}
				options={modes}
				value={chosen}
				onchange={(value: string) => (choice = value)}
			/>
		</div>
		<Button
			class="h-11 px-3"
			disabled={busy || chosen === session.pairing_mode}
			onclick={() => ask(chosen as PairingMode)}
		>
			{m.mode_switch()}
		</Button>
	</div>
{/if}

<ConfirmDialog
	open={target !== null}
	title={m.mode_switch_title({ mode: modes.find((mode) => mode.value === asked)?.label ?? '' })}
	description="{m.mode_switch_text()} {m.mode_switch_reset()}"
	confirm={m.mode_switch()}
	onconfirm={() => target && switchTo(target)}
	oncancel={() => (target = null)}
/>
