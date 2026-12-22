import { m } from '#lib/paraglide/messages.js';

// A tag value as text; what a person typed or a model read is never markup.
export const tagText = (value: string): string => (value === '' ? m.photopage_none() : value);

// A time sent to Immich as people read it, in UTC as the server sends it ("14 Jun 1974, 12:00:00
// UTC"); text that is no time stays as it is.
export function momentText(iso: string, locale: string): string {
	const date = new Date(/(Z|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`);
	if (Number.isNaN(date.getTime())) return iso;
	return new Intl.DateTimeFormat(locale === 'en' ? 'en-GB' : locale, {
		year: 'numeric',
		month: 'short',
		day: 'numeric',
		hour: '2-digit',
		minute: '2-digit',
		second: '2-digit',
		timeZone: 'UTC',
		timeZoneName: 'short'
	}).format(date);
}
