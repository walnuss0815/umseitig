export const TABS = ['details', 'quality', 'history'] as const;
export type Tab = (typeof TABS)[number];

// the tab a URL hash asks for; viewers only have the details
export function tabFrom(hash: string, editor: boolean): Tab {
	const tab = TABS.find((candidate) => `#${candidate}` === hash);
	return editor && tab ? tab : 'details';
}

export const tabHash = (tab: Tab): string => (tab === 'details' ? '' : `#${tab}`);
