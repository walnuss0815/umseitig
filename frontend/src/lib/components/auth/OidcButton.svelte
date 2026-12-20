<script lang="ts">
	import { Button } from '#lib/components/ui/button/index.js';
	import { oidcStartUrl } from '#lib/authConfig.js';
	import { m } from '#lib/paraglide/messages.js';

	let { label, next }: { label: string; next: string | null } = $props();
</script>

<!-- a full page load: the provider's redirects are not routes of the app -->
<Button variant="outline" href={oidcStartUrl(next)} data-sveltekit-reload>
	{label || m.login_oidc()}
</Button>
