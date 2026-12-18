import { getLocale, setLocale } from '#lib/paraglide/runtime.js';

export type Language = 'de' | 'en';

// Reloads the page, because message functions are not reactive.
export function setLanguage(lang: Language) {
	if (getLocale() !== lang) void setLocale(lang);
}
