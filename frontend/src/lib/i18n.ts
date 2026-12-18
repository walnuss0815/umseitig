import { writable } from 'svelte/store';
import { m } from '#lib/paraglide/messages.js';
import { getLocale, setLocale } from '#lib/paraglide/runtime.js';

export type Language = 'de' | 'en';

// Message functions are not reactive; the root layout re-renders its tree when this changes.
export const locale = writable<string>(getLocale());

export function setLanguage(lang: Language) {
	if (getLocale() === lang) return;
	void setLocale(lang, { reload: false });
	locale.set(lang);
}

export const languageOptions = () => [
	{ value: 'de', label: m.language_de() },
	{ value: 'en', label: m.language_en() }
];
