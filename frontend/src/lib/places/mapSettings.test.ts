import { beforeEach, expect, test, vi } from 'vitest';

const get = vi.hoisted(() => vi.fn());
vi.mock('#lib/api/client.js', () => ({ api: { GET: get } }));

import { forgetMapSettings, loadMapSettings, mapLocale } from './mapSettings.js';

const settings = { enabled: true, light_style: 'https://a/l', dark_style: 'https://a/d' };

beforeEach(() => {
	get.mockReset();
	forgetMapSettings();
});

test('the settings are asked once', async () => {
	get.mockResolvedValue({ data: settings });
	expect(await loadMapSettings()).toEqual(settings);
	expect(await loadMapSettings()).toEqual(settings);
	expect(get).toHaveBeenCalledTimes(1);
});

test('an error is null, and the next call asks again', async () => {
	get.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ data: settings });
	expect(await loadMapSettings()).toBeNull();
	expect(await loadMapSettings()).toEqual(settings);
	expect(get).toHaveBeenCalledTimes(2);
});

test('a refusal is null', async () => {
	get.mockResolvedValue({ data: undefined });
	expect(await loadMapSettings()).toBeNull();
});

test('every one of the 25 texts of maplibre is translated', () => {
	const locale = mapLocale();
	expect(Object.keys(locale)).toHaveLength(25);
	expect(Object.values(locale).every((text) => text.length > 0)).toBe(true);
});
