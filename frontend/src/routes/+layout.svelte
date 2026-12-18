<script lang="ts">
	import { ModeWatcher } from 'mode-watcher';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { Toaster } from '#lib/components/ui/sonner/index.js';
	import './layout.css';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();

	$effect(() => {
		document.documentElement.lang = getLocale();
	});
</script>

<ModeWatcher />
<Toaster />
{@render children()}
