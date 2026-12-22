<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { Button } from '#lib/components/ui/button/index.js';
	import { m } from '#lib/paraglide/messages.js';
</script>

<div class="mx-auto grid max-w-md place-items-center gap-4 p-8 text-center">
	<PageTitle title={String(page.status)} />
	<h1 class="text-4xl font-semibold">{page.status}</h1>
	<p class="text-muted-foreground">
		{page.status === 404 ? m.error_page_not_found() : m.error_page_generic()}
	</p>
	<Button href={resolve('/')} variant="outline">{m.error_page_home()}</Button>
</div>
