<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { invalidate } from '$app/navigation';
	import { resolve } from '$app/paths';
	import PencilIcon from '@lucide/svelte/icons/pencil';
	import Trash2Icon from '@lucide/svelte/icons/trash-2';
	import { toast } from 'svelte-sonner';
	import { api, type TagOut } from '#lib/api/client.js';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import TagRenameDialog from '#lib/components/tags/TagRenameDialog.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Table from '#lib/components/ui/table/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import { tagDeleteText } from '#lib/plurals.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const editor = $derived(data.user?.role === 'admin' || data.user?.role === 'editor');
	let renaming = $state<TagOut | null>(null);
	let deleting = $state<TagOut | null>(null);
	// takes focus when the delete button of the tag is gone
	let heading = $state<HTMLElement>();
	let deleted = false;
	let removing = false;

	async function saved() {
		renaming = null;
		await invalidate('app:tags');
	}

	async function remove(tag: TagOut) {
		if (removing) return;
		removing = true;
		try {
			const { error, response } = await api.DELETE('/tags/{tag_id}', {
				params: { path: { tag_id: tag.id } }
			});
			if (!response.ok) toast.error(errorText(error, response));
			else {
				toast.success(m.tags_deleted({ name: tag.name }));
				deleted = true;
			}
		} catch {
			toast.error(m.error_unknown());
		}
		await invalidate('app:tags');
		removing = false;
		deleting = null;
	}

	function afterClose(event: Event) {
		if (!deleted) return;
		deleted = false;
		event.preventDefault();
		heading?.focus();
	}
</script>

<div class="grid gap-4 p-4">
	<div class="grid gap-1">
		<p class="text-sm text-muted-foreground">
			<a href={resolve('/albums')} class="underline-offset-4 hover:underline">
				{m.albums_title()}
			</a>
		</p>
		<PageTitle title={m.tags_title()} />
		<h1 bind:this={heading} tabindex="-1" class="text-xl font-semibold">{m.tags_title()}</h1>
	</div>

	{#if data.failed}
		<p role="alert" class="text-sm text-destructive">{m.tags_load_failed()}</p>
	{:else if data.tags.length === 0}
		<p class="py-8 text-center text-muted-foreground">{m.tags_empty()}</p>
	{:else}
		<Table.Root>
			<Table.Header>
				<Table.Row>
					<Table.Head>{m.tag_name()}</Table.Head>
					<Table.Head>{m.tags_col_photos()}</Table.Head>
					{#if editor}
						<Table.Head></Table.Head>
					{/if}
				</Table.Row>
			</Table.Header>
			<Table.Body>
				{#each data.tags as tag (tag.id)}
					<Table.Row>
						<Table.Cell class="font-medium break-words whitespace-normal">{tag.name}</Table.Cell>
						<Table.Cell>{tag.photo_count}</Table.Cell>
						{#if editor}
							<Table.Cell class="text-right whitespace-nowrap">
								<Button
									variant="ghost"
									size="icon"
									aria-label="{m.tags_rename()}: {tag.name}"
									onclick={() => (renaming = tag)}
								>
									<PencilIcon aria-hidden="true" />
								</Button>
								<Button
									variant="ghost"
									size="icon"
									aria-label="{m.tags_delete()}: {tag.name}"
									onclick={() => (deleting = tag)}
								>
									<Trash2Icon aria-hidden="true" />
								</Button>
							</Table.Cell>
						{/if}
					</Table.Row>
				{/each}
			</Table.Body>
		</Table.Root>
	{/if}
</div>

{#if editor}
	{#if renaming}
		<TagRenameDialog tag={renaming} onclose={() => (renaming = null)} onsaved={saved} />
	{/if}

	<ConfirmDialog
		open={deleting !== null}
		title={m.tags_delete_title({ name: deleting?.name ?? '' })}
		description={tagDeleteText(deleting?.photo_count ?? 0)}
		confirm={m.tags_delete()}
		destructive
		onconfirm={() => deleting && remove(deleting)}
		oncancel={() => (deleting = null)}
		oncloseautofocus={afterClose}
	/>
{/if}
