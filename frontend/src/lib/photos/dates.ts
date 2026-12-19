import { m } from '#lib/paraglide/messages.js';
import { getLocale } from '#lib/paraglide/runtime.js';

// The first month of each season, as the date rules store them (spring 1 Mar … winter 1 Dec).
const SEASONS: Record<number, (params: { year: number }) => string> = {
	3: m.date_season_spring,
	6: m.date_season_summer,
	9: m.date_season_autumn,
	12: m.date_season_winter
};

// A stored date ("1974-06-01T00:00:00", a calendar value without time zone) as people say it:
// "1 June 1974" for a day, "June 1974", "Summer 1974", "1974", "the 1970s".
export function formatDate(
	value: string,
	precision: string | null,
	approximate: boolean,
	locale = getLocale()
): string {
	const [year, month, day, hour = 0, minute = 0] = value.split(/\D/).map(Number);
	const date = new Date(year, month - 1, day, hour, minute);
	const format = (options: Intl.DateTimeFormatOptions) =>
		new Intl.DateTimeFormat(locale, options).format(date);
	const text =
		precision === 'minute'
			? format({ dateStyle: 'long', timeStyle: 'short' })
			: precision === 'month'
				? format({ year: 'numeric', month: 'long' })
				: precision === 'season'
					? (SEASONS[month] ?? m.date_season_summer)({ year })
					: precision === 'year'
						? String(year)
						: precision === 'decade'
							? m.date_decade({ decade: Math.floor(year / 10) * 10 })
							: format({ dateStyle: 'long' });
	return approximate ? m.date_approximate({ date: text }) : text;
}

const ERRORS: Record<string, () => string> = {
	invalid_date: m.error_invalid_date,
	future: m.error_future,
	unrecognised: m.error_unrecognised,
	no_year: m.error_no_year
};

// Why `POST /dates/parse` did not read a text.
export const dateErrorText = (code: string) => (ERRORS[code] ?? m.error_unknown)();
