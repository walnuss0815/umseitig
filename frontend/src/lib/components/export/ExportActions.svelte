<script lang="ts">
	import DownloadIcon from '@lucide/svelte/icons/download';
	import SendIcon from '@lucide/svelte/icons/send';
	import { toast } from 'svelte-sonner';
	import { Button } from '#lib/components/ui/button/index.js';
	import { downloadJpeg, downloadZip, refusalText, ZIP_MAX } from '#lib/export/download.js';
	import { m } from '#lib/paraglide/messages.js';

	let {
		disabled,
		photoIds,
		albumId,
		onexport
	}: {
		disabled: boolean;
		photoIds: string[];
		// the album page: its photos are filed under it
		albumId?: string;
		onexport: () => void;
	} = $props();

	let busy = $state(false);
	// The server makes one ZIP at a time and says so to a second request; a few seconds of waiting
	// keeps a double click from earning that message.
	const ZIP_PAUSE_MS = 4000;
	let timer: ReturnType<typeof setTimeout> | undefined;
	$effect(() => () => clearTimeout(timer));

	async function download() {
		if (photoIds.length > ZIP_MAX) {
			toast.error(m.export_zip_too_many({ max: ZIP_MAX }));
			return;
		}
		if (photoIds.length !== 1) {
			toast.info(m.export_zip_preparing());
			downloadZip(photoIds, albumId, (text) => toast.error(refusalText(text)));
			busy = true;
			timer = setTimeout(() => (busy = false), ZIP_PAUSE_MS);
			return;
		}
		busy = true;
		const error = await downloadJpeg(photoIds[0]);
		busy = false;
		if (error) toast.error(error);
	}
</script>

<Button variant="outline" class="px-3" disabled={disabled || busy} onclick={download}>
	<DownloadIcon aria-hidden="true" />
	{m.export_download()}
</Button>
<Button variant="outline" class="px-3" {disabled} onclick={onexport}>
	<SendIcon aria-hidden="true" />
	{m.export_open()}
</Button>
