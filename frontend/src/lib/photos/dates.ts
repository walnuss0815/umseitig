import type { ParsedDate, PhotoOut } from '#lib/api/client.js';
import { m } from '#lib/paraglide/messages.js';
import { getLocale } from '#lib/paraglide/runtime.js';

// The first month of each season, as the date rules store them (spring 1 Mar … winter 1 Dec).
const SEASONS: Record<number, (params: { year: number }) => string> = {
	3: m.date_season_spring,
	6: m.date_season_summer,
	9: m.date_season_autumn,
	12: m.date_season_winter
};

// The fixed hours the date rules give a part of the day.
const PARTS: Record<number, typeof m.date_part_morning> = {
	9: m.date_part_morning,
	15: m.date_part_afternoon,
	19: m.date_part_evening,
	22: m.date_part_night
};

// A stored date ("1974-06-01T00:00:00", a calendar value without time zone) as people say it:
// "1 June 1974" for a day (the day comes before the month in English too), "June 1974",
// "Summer 1974", "1974" ("1974–1976" with an `end`), "the 1970s".
export function formatDate(
	value: string,
	precision: string | null,
	approximate = false,
	end: string | null = null,
	locale = getLocale()
): string {
	const [year, month, day, hour = 0, minute = 0] = value.split(/\D/).map(Number);
	const date = new Date(year, month - 1, day, hour, minute);
	const format = (options: Intl.DateTimeFormatOptions) =>
		new Intl.DateTimeFormat(locale === 'en' ? 'en-GB' : locale, options).format(date);
	const part = precision === 'part_of_day' ? PARTS[hour] : undefined;
	const text =
		precision === 'part_of_day' && part
			? m.date_part_of_day(
					{ date: format({ dateStyle: 'long' }), part: part({}, { locale }) },
					{ locale }
				)
			: precision === 'minute' || precision === 'part_of_day'
				? format({ dateStyle: 'long', timeStyle: 'short' })
				: precision === 'month'
					? format({ year: 'numeric', month: 'long' })
					: precision === 'season'
						? (SEASONS[month] ?? m.date_season_summer)({ year })
						: precision === 'year'
							? end
								? `${year}–${Number(end.split(/\D/)[0])}`
								: String(year)
							: precision === 'decade'
								? m.date_decade({ decade: Math.floor(year / 10) * 10 })
								: format({ dateStyle: 'long' });
	return approximate ? m.date_approximate({ date: text }) : text;
}

const ERRORS: Record<string, () => string> = {
	invalid_date: m.error_invalid_date,
	future: m.error_future,
	unrecognised: m.error_unrecognised,
	no_year: m.error_no_year,
	part_of_day_needs_day: m.error_part_of_day_needs_day
};

// Why `POST /dates/parse` did not read a text.
export const dateErrorText = (code: string) => (ERRORS[code] ?? m.error_unknown)();

// "Summer 74 → Summer 1974, approximate", or null while there is nothing to say.
export function describeDate(parsed: ParsedDate): string | null {
	if (parsed.error || parsed.value === null) return null;
	const date = formatDate(parsed.value, parsed.precision, false, parsed.end);
	const params = { text: parsed.text, date };
	return parsed.approximate
		? m.photopage_date_understood_approximate(params)
		: m.photopage_date_understood(params);
}

// The text that makes a suggested date typed in: unambiguous in every locale.
export const isoDay = (iso: string) => iso.slice(0, 10);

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
