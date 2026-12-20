<script lang="ts">
	import ReviewScreen from '#lib/components/review/ReviewScreen.svelte';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();
</script>

{#key data.albumId}
	<ReviewScreen albumId={data.albumId} />
{/key}
