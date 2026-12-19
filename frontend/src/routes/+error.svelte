<script lang="ts">
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { buttonVariants } from '#lib/components/ui/button/index.js';
	import { m } from '#lib/paraglide/messages.js';
</script>

<div class="mx-auto grid max-w-md place-items-center gap-4 p-8 text-center">
	<h1 class="text-4xl font-semibold">{page.status}</h1>
	<p class="text-muted-foreground">
		{page.status === 404 ? m.error_page_not_found() : m.error_page_generic()}
	</p>
	<a href={resolve('/')} class={buttonVariants({ variant: 'outline' })}>{m.error_page_home()}</a>
</div>
