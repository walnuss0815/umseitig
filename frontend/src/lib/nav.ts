import type { Component } from 'svelte';
import CopyIcon from '@lucide/svelte/icons/copy';
import FolderIcon from '@lucide/svelte/icons/folder';
import ImageIcon from '@lucide/svelte/icons/image';
import ListChecksIcon from '@lucide/svelte/icons/list-checks';
import MapPinIcon from '@lucide/svelte/icons/map-pin';
import ScanIcon from '@lucide/svelte/icons/scan-line';
import SendIcon from '@lucide/svelte/icons/send';
import SettingsIcon from '@lucide/svelte/icons/settings';
import TagIcon from '@lucide/svelte/icons/tag';
import TrashIcon from '@lucide/svelte/icons/trash-2';
import type { UserOut } from '#lib/api/client.js';
import { m } from '#lib/paraglide/messages.js';

export type NavRoute =
	| '/'
	| '/albums'
	| '/tags'
	| '/places'
	| '/review'
	| '/import'
	| '/exports'
	| '/duplicates'
	| '/trash'
	| '/settings';

export type NavItem = {
	route: NavRoute; // a SvelteKit route id; AppShell links it with resolve(item.route)
	label: () => string; // a paraglide message, called at render time
	icon: Component; // a @lucide/svelte icon
	phone?: true; // stays in the phone bar; every other item goes under More
	badge?: 'review' | 'duplicates'; // which count store AppShell shows next to it
};

export function navItems(role: UserOut['role']): NavItem[] {
	const editor = role === 'admin' || role === 'editor';
	const items: (NavItem | false)[] = [
		{ route: '/', label: () => m.nav_photos(), icon: ImageIcon, phone: true },
		{ route: '/albums', label: () => m.nav_albums(), icon: FolderIcon, phone: true },
		{ route: '/tags', label: () => m.nav_tags(), icon: TagIcon },
		{ route: '/places', label: () => m.nav_places(), icon: MapPinIcon },
		editor && {
			route: '/review',
			label: () => m.nav_review(),
			icon: ListChecksIcon,
			phone: true,
			badge: 'review'
		},
		editor && { route: '/import', label: () => m.nav_import(), icon: ScanIcon },
		editor && { route: '/exports', label: () => m.nav_exports(), icon: SendIcon },
		editor && {
			route: '/duplicates',
			label: () => m.nav_duplicates(),
			icon: CopyIcon,
			badge: 'duplicates'
		},
		editor && { route: '/trash', label: () => m.nav_trash(), icon: TrashIcon },
		{ route: '/settings', label: () => m.nav_settings(), icon: SettingsIcon }
	];
	return items.filter((item) => item !== false);
}
