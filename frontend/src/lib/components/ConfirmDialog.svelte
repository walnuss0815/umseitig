<script lang="ts">
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { m } from '#lib/paraglide/messages.js';

	let {
		open,
		title,
		description,
		confirm,
		destructive = false,
		focusConfirm = false,
		onconfirm,
		oncancel,
		oncloseautofocus
	}: {
		open: boolean;
		title: string;
		description: string;
		confirm: string;
		destructive?: boolean;
		// for a question that Enter answers: the confirm button has the focus when the dialog opens
		focusConfirm?: boolean;
		onconfirm: () => void;
		oncancel: () => void;
		oncloseautofocus?: (event: Event) => void;
	} = $props();

	let confirmButton = $state<HTMLElement | null>(null);

	function openFocus(event: Event) {
		if (!focusConfirm || !confirmButton) return;
		event.preventDefault();
		confirmButton.focus();
	}
</script>

<Dialog.Root {open} onOpenChange={(next) => !next && oncancel()}>
	<Dialog.Content onOpenAutoFocus={openFocus} onCloseAutoFocus={oncloseautofocus}>
		<Dialog.Header>
			<Dialog.Title>{title}</Dialog.Title>
			<Dialog.Description>{description}</Dialog.Description>
		</Dialog.Header>
		<Dialog.Footer>
			<Button variant="outline" onclick={oncancel}>{m.check_cancel()}</Button>
			<Button
				bind:ref={confirmButton}
				variant={destructive ? 'destructive' : 'default'}
				onclick={onconfirm}
			>
				{confirm}
			</Button>
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>
