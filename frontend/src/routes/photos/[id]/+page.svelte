<script lang="ts">
	import PhotoEditor from '#lib/components/photo/PhotoEditor.svelte';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();
</script>

{#if data.user}
	{#key data.photo.id}
		<PhotoEditor
			initial={data.photo}
			user={data.user}
			albums={data.albums}
			tags={data.tags}
			neighbours={data.neighbours}
			query={data.query}
		/>
	{/key}
{/if}
