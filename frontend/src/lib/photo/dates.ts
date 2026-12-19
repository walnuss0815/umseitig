import type { ParsedDate, PhotoOut } from '#lib/api/client.js';
import { m } from '#lib/paraglide/messages.js';
import { getLocale } from '#lib/paraglide/runtime.js';

// The day comes before the month in English too.
const intl = () => (getLocale() === 'en' ? 'en-GB' : getLocale());

// The API sends dates without a zone; they are wall-clock values, so they are read as UTC and
// shown as UTC.
const utc = (iso: string) => new Date(/(Z|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`);

export function formatDate(iso: string, precision: string | null, end?: string | null): string {
	const date = utc(iso);
	const show = (options: Intl.DateTimeFormatOptions) =>
		new Intl.DateTimeFormat(intl(), { timeZone: 'UTC', ...options }).format(date);
	switch (precision) {
		case 'minute':
			return show({ dateStyle: 'long', timeStyle: 'short' });
		case 'month':
			return show({ month: 'long', year: 'numeric' });
		case 'year':
			return end
				? `${date.getUTCFullYear()}–${utc(end).getUTCFullYear()}`
				: String(date.getUTCFullYear());
		case 'decade':
			return m.photopage_decade({ decade: Math.floor(date.getUTCFullYear() / 10) * 10 });
		default:
			return show({ dateStyle: 'long' });
	}
}

// "Summer 74 → 1 June 1974, approximate", or null while there is nothing to say.
export function describeDate(parsed: ParsedDate): string | null {
	if (parsed.error || parsed.value === null) return null;
	const date = formatDate(parsed.value, parsed.precision, parsed.end);
	const params = { text: parsed.text, date };
	return parsed.approximate
		? m.photopage_date_understood_approximate(params)
		: m.photopage_date_understood(params);
}

// The text that makes a suggested date typed in: unambiguous in every locale.
export function isoDay(iso: string): string {
	return utc(iso).toISOString().slice(0, 10);
}

// The reading the server kept for a saved date, in the shape of a fresh one; null for a photo
// without a date. A written range (1974–76) is shown by its first year, the end is not stored.
export function storedReading(
	photo: Pick<PhotoOut, 'date_text' | 'date_value' | 'date_precision' | 'date_approximate'>
): ParsedDate | null {
	if (!photo.date_value) return null;
	return {
		text: photo.date_text ?? '',
		value: photo.date_value,
		precision: photo.date_precision as ParsedDate['precision'],
		approximate: photo.date_approximate,
		error: null,
		suggestion: null,
		end: null
	};
}
