<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { invalidateAll } from '$app/navigation';
	import KeyRoundIcon from '@lucide/svelte/icons/key-round';
	import PencilIcon from '@lucide/svelte/icons/pencil';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import type { UserOut } from '#lib/api/client.js';
	import { Badge } from '#lib/components/ui/badge/index.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Table from '#lib/components/ui/table/index.js';
	import UserCreateDialog from '#lib/components/users/UserCreateDialog.svelte';
	import UserEditDialog from '#lib/components/users/UserEditDialog.svelte';
	import UserPasswordDialog from '#lib/components/users/UserPasswordDialog.svelte';
	import { roleOptions } from '#lib/components/users/roles.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	let dialog = $state<{ kind: 'create' } | { kind: 'edit' | 'password'; user: UserOut } | null>(
		null
	);

	async function saved() {
		dialog = null;
		await invalidateAll();
	}
</script>

<div class="grid gap-4 p-4">
	<div class="flex items-center justify-between gap-2">
		<PageTitle title={m.users_title()} />
		<h1 class="text-xl font-semibold">{m.users_title()}</h1>
		<Button onclick={() => (dialog = { kind: 'create' })}>
			<PlusIcon aria-hidden="true" />
			{m.users_create()}
		</Button>
	</div>

	<Table.Root>
		<Table.Header>
			<Table.Row>
				<Table.Head>{m.field_username()}</Table.Head>
				<Table.Head>{m.field_display_name()}</Table.Head>
				<Table.Head>{m.field_role()}</Table.Head>
				<Table.Head>{m.users_col_status()}</Table.Head>
				<Table.Head></Table.Head>
			</Table.Row>
		</Table.Header>
		<Table.Body>
			{#each data.users as user (user.id)}
				<Table.Row>
					<Table.Cell class="font-medium">{user.username}</Table.Cell>
					<Table.Cell>{user.display_name}</Table.Cell>
					<Table.Cell>{roleOptions().find((role) => role.value === user.role)?.label}</Table.Cell>
					<Table.Cell>
						<Badge variant={user.disabled ? 'secondary' : 'outline'}>
							{user.disabled ? m.users_disabled() : m.users_active()}
						</Badge>
						{#if user.oidc}
							<Badge variant="secondary">{m.users_oidc()}</Badge>
						{/if}
					</Table.Cell>
					<Table.Cell class="text-right whitespace-nowrap">
						<Button
							variant="ghost"
							size="icon"
							aria-label="{m.users_edit()}: {user.username}"
							onclick={() => (dialog = { kind: 'edit', user })}
						>
							<PencilIcon aria-hidden="true" />
						</Button>
						{#if !user.oidc}
							<Button
								variant="ghost"
								size="icon"
								aria-label="{m.users_reset_password()}: {user.username}"
								onclick={() => (dialog = { kind: 'password', user })}
							>
								<KeyRoundIcon aria-hidden="true" />
							</Button>
						{/if}
					</Table.Cell>
				</Table.Row>
			{/each}
		</Table.Body>
	</Table.Root>
</div>

{#if dialog?.kind === 'create'}
	<UserCreateDialog onclose={() => (dialog = null)} onsaved={saved} />
{:else if dialog?.kind === 'edit'}
	<UserEditDialog user={dialog.user} onclose={() => (dialog = null)} onsaved={saved} />
{:else if dialog?.kind === 'password'}
	<UserPasswordDialog user={dialog.user} onclose={() => (dialog = null)} onsaved={saved} />
{/if}
