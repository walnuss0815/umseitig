import { readFileSync } from 'node:fs';
import {
	expect,
	test,
	type APIRequestContext,
	type BrowserContext,
	type Locator,
	type Page
} from '@playwright/test';
import { openNav, userContext } from './library';

type Messages = Record<string, string>;

const load = (locale: string) =>
	JSON.parse(readFileSync(`messages/${locale}.json`, 'utf8')) as Messages;
const messages = { en: load('en'), de: load('de') };

const PASSWORD = 'correct-horse-battery';
const HEADERS = { 'X-Umseitig': '1' };
const ALBUM = 'Photo page';
const HOUSE = "Grandma's house";

test.describe.configure({ mode: 'serial' });
test.setTimeout(120_000);

type Place = { place_name: string | null; latitude: number | null; longitude: number | null };
type PhotoJson = Place & { version: number };

let page: Page;
let viewer: BrowserContext;
let m: Messages;
let albumId = '';
let photo = '';
let before: { id: string; place: Place }[] = [];
const customPlaces: string[] = [];

const photoJson = async (request: APIRequestContext, id: string) =>
	(await (await request.get(`/api/v1/photos/${id}`)).json()) as PhotoJson;

const photosOf = async (request: APIRequestContext) =>
	(
		(await (await request.get(`/api/v1/photos?album_id=${albumId}`)).json()) as {
			items: { id: string }[];
		}
	).items.map((item) => item.id);

async function setPlace(request: APIRequestContext, id: string, place: Place) {
	const { version } = await photoJson(request, id);
	const given = place.place_name !== null || place.latitude !== null;
	const response = await request.patch(`/api/v1/photos/${id}`, {
		headers: HEADERS,
		data: {
			version,
			place: given
				? { name: place.place_name, latitude: place.latitude, longitude: place.longitude }
				: null
		}
	});
	expect(response.ok()).toBe(true);
}

const field = (label: string) => page.getByLabel(label, { exact: true });
const nameField = () => field(m.photopage_place_name);
const latitude = () => field(m.photopage_latitude);
const longitude = () => field(m.photopage_longitude);
const option = (name: string) => page.getByRole('option', { name });

async function open() {
	await page.goto(`/photos/${photo}`);
	await expect(page.getByRole('heading', { name: m.photopage_title, level: 1 })).toBeVisible();
}

test.beforeAll(async ({ browser }, testInfo) => {
	const { baseURL, locale } = testInfo.project.use;
	m = messages[locale?.startsWith('de') ? 'de' : 'en'];
	const context = await browser.newContext({ baseURL, locale });
	// the style of the map picker is never fetched from the internet
	await context.route('https://tiles.openfreemap.org/**', (route) => route.abort());
	const login = await context.request.post('/api/v1/auth/login', {
		headers: HEADERS,
		data: { username: 'admin', password: PASSWORD }
	});
	expect(login.ok()).toBe(true);
	const albums = (await (await context.request.get('/api/v1/albums')).json()) as {
		id: string;
		name: string;
	}[];
	albumId = albums.find((album) => album.name === ALBUM)!.id;
	const ids = await photosOf(context.request);
	before = await Promise.all(
		ids.map(async (id) => {
			const { place_name, latitude, longitude } = await photoJson(context.request, id);
			return { id, place: { place_name, latitude, longitude } };
		})
	);
	photo = ids[0];
	const created = await context.request.post('/api/v1/custom-places', {
		headers: HEADERS,
		data: { name: HOUSE, aliases: ["Oma's"], latitude: 51.1, longitude: 17.0 }
	});
	expect(created.status()).toBe(201);
	customPlaces.push(((await created.json()) as { id: string }).id);
	viewer = await userContext(browser, testInfo, context, 'placesviewer', 'viewer');
	page = await context.newPage();
});

test.afterAll(async () => {
	const request = page.context().request;
	for (const { id, place } of before) {
		await setPlace(request, id, place);
		const open = (await (
			await request.get(`/api/v1/suggestions?photo_id=${id}&state=open`)
		).json()) as { id: string }[];
		for (const suggestion of open) {
			await request.post(`/api/v1/suggestions/${suggestion.id}/ignore`, { headers: HEADERS });
		}
	}
	for (const id of customPlaces) {
		await request.delete(`/api/v1/custom-places/${id}`, { headers: HEADERS });
	}
	const after = await Promise.all(
		(await photosOf(request)).map(async (id) => {
			const { place_name, latitude, longitude } = await photoJson(request, id);
			return { id, place: { place_name, latitude, longitude } };
		})
	);
	expect(after).toEqual(before);
	await viewer.close();
	await page.context().close();
});

test('a match adds coordinates and keeps the typed name', async () => {
	await open();
	const asked: number[] = [];
	page.on('request', (request) => {
		if (request.url().includes('/api/v1/places')) asked.push(Date.now());
	});
	await nameField().fill("Grandma's place");
	const typed = Date.now();
	await option(HOUSE).click();
	expect(asked.length).toBeGreaterThan(0);
	expect(asked[0] - typed).toBeGreaterThanOrEqual(200);
	await expect(nameField()).toHaveValue("Grandma's place");
	await expect(latitude()).toHaveValue('51.1');
	await expect(longitude()).toHaveValue('17');

	await page.getByTestId('save').click();
	await expect(page.getByText(m.photopage_saved, { exact: true })).toBeVisible();
	await page.reload();
	await expect(nameField()).toHaveValue("Grandma's place");
	await expect(latitude()).toHaveValue('51.1');
	await expect(longitude()).toHaveValue('17');
});

test('a prefix pick takes the matched name', async () => {
	await open();
	await nameField().fill('Grand');
	await option(HOUSE).click();
	await expect(nameField()).toHaveValue(HOUSE);
	await expect(latitude()).toHaveValue('51.1');
});

test('a name without coordinates warns, a pasted pair fills both fields', async () => {
	await open();
	await latitude().fill('');
	await longitude().fill('');
	await nameField().fill('Irgendwo');
	const warning = page.getByText(m.place_no_coordinates, { exact: true });
	await expect(warning).toBeVisible();
	await expect(nameField()).toHaveAttribute('aria-describedby', /./);

	const paste = (label: string, text: string) =>
		field(label).evaluate((input, pasted) => {
			const data = new DataTransfer();
			data.setData('text/plain', pasted);
			const event = new ClipboardEvent('paste', {
				clipboardData: data,
				bubbles: true,
				cancelable: true
			});
			input.dispatchEvent(event);
			return event.defaultPrevented;
		}, text);
	expect(await paste(m.photopage_longitude, '51.1079, 17.0385')).toBe(true);
	await expect(latitude()).toHaveValue('51.1079');
	await expect(longitude()).toHaveValue('17.0385');
	await expect(warning).toHaveCount(0);
});

test('Enter picks a match only after the arrow keys moved to it', async () => {
	await open();
	await latitude().fill('');
	await longitude().fill('');
	// bits-ui highlights the first match by itself: Enter must not take it, and must reach the form
	type Seen = { seen?: KeyboardEvent };
	await page.evaluate(() =>
		window.addEventListener(
			'keydown',
			(event) => {
				if (event.key === 'Enter') (window as Seen).seen = event;
			},
			{ capture: true }
		)
	);
	await nameField().fill('Grand');
	await expect(option(HOUSE)).toBeVisible();
	await page.keyboard.press('Enter');
	expect(await page.evaluate(() => (window as Seen).seen?.defaultPrevented)).toBe(false);
	await expect(nameField()).toHaveValue('Grand');
	await expect(latitude()).toHaveValue('');
	await expect(longitude()).toHaveValue('');
	await expect(option(HOUSE)).toHaveCount(0);

	await nameField().fill('Grandm');
	await expect(option(HOUSE)).toBeVisible();
	await page.keyboard.press('ArrowDown');
	await page.keyboard.press('Enter');
	await expect(nameField()).toHaveValue("Grandma's house");
	await expect(latitude()).toHaveValue('51.1');
});

test('the first arrow key keeps the first match; Enter while composing is left alone', async () => {
	const created = await page.context().request.post('/api/v1/custom-places', {
		headers: HEADERS,
		data: { name: "Grandma's garden", aliases: [], latitude: 52.2, longitude: 18.0 }
	});
	expect(created.status()).toBe(201);
	const garden = ((await created.json()) as { id: string }).id;
	customPlaces.push(garden);
	try {
		await open();
		await latitude().fill('');
		await longitude().fill('');
		// two prefix matches, the garden sorts first: ArrowDown then Enter takes it, not the second
		await nameField().fill('Grandma');
		await expect(option(HOUSE)).toBeVisible();
		await page.keyboard.press('ArrowDown');
		await page.keyboard.press('Enter');
		await expect(nameField()).toHaveValue("Grandma's garden");
		await expect(latitude()).toHaveValue('52.2');

		// a second ArrowDown does move on
		await nameField().fill('Grandma');
		await expect(option(HOUSE)).toBeVisible();
		await page.keyboard.press('ArrowDown');
		await page.keyboard.press('ArrowDown');
		await page.keyboard.press('Enter');
		await expect(nameField()).toHaveValue(HOUSE);

		// Home and End only move the caret: Enter after them is still no pick
		await latitude().fill('');
		await longitude().fill('');
		await nameField().fill('Grandma');
		await expect(option(HOUSE)).toBeVisible();
		await page.keyboard.press('Home');
		await page.keyboard.press('Enter');
		await expect(nameField()).toHaveValue('Grandma');
		await expect(latitude()).toHaveValue('');
		await expect(longitude()).toHaveValue('');

		// PageDown counts as moving, Enter then takes what it reached: the last item, "Create place"
		await nameField().fill('Grandma');
		await expect(option(HOUSE)).toBeVisible();
		await expect(option(m.places_create_typed.replace('{name}', 'Grandma'))).toBeVisible();
		await page.keyboard.press('PageDown');
		await page.keyboard.press('Enter');
		const create = page.getByRole('dialog');
		await expect(create.getByLabel(m.places_name, { exact: true })).toHaveValue('Grandma');
		await create.getByRole('button', { name: m.cancel, exact: true }).click();
		await expect(create).toHaveCount(0);

		// Enter of an input method that is composing is not ours: the list stays open
		await nameField().fill('Grandma');
		await expect(option(HOUSE)).toBeVisible();
		const composing = await nameField().evaluate((input) => {
			const event = new KeyboardEvent('keydown', {
				key: 'Enter',
				isComposing: true,
				bubbles: true,
				cancelable: true
			});
			input.dispatchEvent(event);
			return event.defaultPrevented;
		});
		expect(composing).toBe(false);
		await expect(option(HOUSE)).toBeVisible();
	} finally {
		await page.context().request.delete(`/api/v1/custom-places/${garden}`, { headers: HEADERS });
	}
});

test('a name that looks like a pair stays a name', async () => {
	await open();
	await latitude().fill('');
	await longitude().fill('');
	await nameField().fill('2 15');
	await expect(latitude()).toHaveValue('');
	await expect(longitude()).toHaveValue('');
	// a pair pasted into the name is a name too
	const prevented = await nameField().evaluate((input) => {
		const data = new DataTransfer();
		data.setData('text/plain', '51.1079, 17.0385');
		const event = new ClipboardEvent('paste', {
			clipboardData: data,
			bubbles: true,
			cancelable: true
		});
		input.dispatchEvent(event);
		return event.defaultPrevented;
	});
	expect(prevented).toBe(false);
	await expect(latitude()).toHaveValue('');
	await expect(longitude()).toHaveValue('');
});

test('no match is offered while a search for newer text is pending', async () => {
	await open();
	await nameField().fill('Grandm');
	await expect(option(HOUSE)).toBeVisible();

	let release: () => void = () => {};
	const gate = new Promise<void>((resolve) => (release = resolve));
	let held = 0;
	await page.route('**/api/v1/places?*', async (route) => {
		held++;
		await gate;
		await route.continue();
	});
	await nameField().fill('Grandma');
	await expect.poll(() => held, { timeout: 5_000 }).toBe(1);
	// the list of "Grandm" must not be picked from while "Grandma" is asked
	await expect(option(HOUSE)).toHaveCount(0);
	release();
	await expect(option(HOUSE)).toBeVisible();
	await page.unroute('**/api/v1/places?*');
});

test('bulk "Set place" and the album form use the same field', async () => {
	await page.goto('/');
	await page.getByTestId('photo-tile').getByRole('checkbox').first().click();
	await page
		.getByRole('region', { name: m.select_bar })
		.getByRole('button', { name: m.bulk_place })
		.click();
	const dialog = page.getByRole('dialog');
	await dialog.getByLabel(m.bulk_place_name, { exact: true }).fill("Grandma's place");
	await option(HOUSE).click();
	await expect(dialog.getByLabel(m.bulk_place_latitude, { exact: true })).toHaveValue('51.1');
	// Escape in the create dialog closes only that dialog
	await dialog.getByLabel(m.bulk_place_name, { exact: true }).fill('Zzyx');
	await option(m.places_create_typed.replace('{name}', 'Zzyx')).click();
	const create = page.getByRole('dialog').filter({ hasText: m.places_new });
	await expect(create).toBeVisible();
	await page.keyboard.press('Escape');
	await expect(create).toHaveCount(0);
	await expect(page.getByRole('dialog')).toHaveCount(1);
	await expect(dialog.getByLabel(m.bulk_place_name, { exact: true })).toHaveValue('Zzyx');
	await dialog.getByRole('button', { name: m.cancel }).click();

	await page.goto(`/albums/${albumId}`);
	await page.getByRole('button', { name: m.album_edit, exact: true }).click();
	await page.getByLabel(m.bulk_place_name, { exact: true }).fill("Grandma's place");
	await option(HOUSE).click();
	await expect(page.getByLabel(m.bulk_place_longitude, { exact: true })).toHaveValue('17');
});

test('a saved name is completed as a suggestion that keeps the name', async () => {
	await setPlace(page.context().request, photo, {
		place_name: "Oma's",
		latitude: null,
		longitude: null
	});
	await expect
		.poll(
			async () =>
				(
					(await (
						await page.request.get(`/api/v1/suggestions?photo_id=${photo}&state=open`)
					).json()) as { field: string; origin: string }[]
				).some((s) => s.field === 'place' && s.origin === 'lookup'),
			{ timeout: 30_000 }
		)
		.toBe(true);

	await open();
	const suggestion = page.locator('[data-testid=field-suggestion][data-field=place]');
	await expect(suggestion).toContainText(
		m.review_source.replace('{source}', m.review_source_places)
	);
	// it adds coordinates to the name: no hint that it replaces a value of the person's
	await expect(suggestion).toContainText(m.review_adds_coordinates.replace('{name}', "Oma's"));
	await expect(suggestion).not.toContainText(m.review_over_confirmed.split('{value}')[0]);
	await suggestion.getByTestId('field-accept').click();
	await expect(nameField()).toHaveValue("Oma's");
	await expect(latitude()).toHaveValue('51.1');
	await expect(longitude()).toHaveValue('17');
});

const request = () => page.context().request;

type Custom = { id: string; name: string; aliases: string[]; version: number };

async function createPlace(name: string, latitude: number, longitude: number) {
	const created = await request().post('/api/v1/custom-places', {
		headers: HEADERS,
		data: { name, aliases: [], latitude, longitude }
	});
	expect(created.status()).toBe(201);
	const place = (await created.json()) as Custom;
	customPlaces.push(place.id);
	return place;
}

const customByName = async (name: string) =>
	((await (await request().get('/api/v1/custom-places')).json()) as Custom[]).find(
		(place) => place.name === name
	);

const row = (name: string) => page.getByRole('row', { name: new RegExp(name) });

test('a viewer sees the places but cannot change them', async () => {
	const viewerPage = await viewer.newPage();
	await viewerPage.goto('/');
	await openNav(viewerPage, m, m.nav_places);
	await expect(viewerPage).toHaveURL(/\/places$/);
	await expect(viewerPage.getByRole('heading', { name: m.places_title, level: 1 })).toBeVisible();
	await expect(viewerPage.getByRole('row', { name: new RegExp(HOUSE) })).toBeVisible();
	await expect(
		viewerPage.getByRole('link', { name: new RegExp(m.places_osm) }).first()
	).toHaveAttribute(
		'href',
		/^https:\/\/www\.openstreetmap\.org\/\?mlat=51\.1&mlon=17#map=15\/51\.1\/17$/
	);
	for (const name of [m.places_new, m.places_edit, m.places_delete])
		await expect(viewerPage.getByRole('button', { name: new RegExp(name) })).toHaveCount(0);
	await viewerPage.close();
});

test('an editor creates a place from the place field and it is offered next time', async () => {
	await open();
	await latitude().fill('');
	await longitude().fill('');
	await nameField().fill('Opas Garten');
	await option(m.places_create_typed.replace('{name}', 'Opas Garten')).click();
	const dialog = page.getByRole('dialog');
	await expect(dialog.getByLabel(m.places_name, { exact: true })).toHaveValue('Opas Garten');
	await dialog.getByLabel(m.photopage_latitude, { exact: true }).fill('50.0');
	await dialog.getByLabel(m.photopage_longitude, { exact: true }).fill('8.0');
	await dialog.getByRole('button', { name: m.save, exact: true }).click();
	await expect(dialog).toHaveCount(0);
	await expect(nameField()).toHaveValue('Opas Garten');
	await expect(latitude()).toHaveValue('50');
	await expect(longitude()).toHaveValue('8');
	customPlaces.push((await customByName('Opas Garten'))!.id);

	// the form starts afresh: the place is offered to whoever types its name next
	await open();
	await nameField().fill('Opas G');
	await expect(option('Opas Garten')).toBeVisible();
});

test('choosing a similar place offers to remember the typed name', async () => {
	await open();
	await latitude().fill('');
	await longitude().fill('');
	await nameField().fill("Grandma's place");
	await option(HOUSE).click();
	await page
		.getByRole('button', {
			name: m.places_remember_alias.replace('{typed}', "Grandma's place").replace('{place}', HOUSE)
		})
		.click();
	await expect(page.getByRole('button', { name: new RegExp(m.places_remember) })).toHaveCount(0);

	await page.goto('/places');
	await expect(row(HOUSE)).toContainText("Grandma's place");
	const found = (await (
		await request().get("/api/v1/places?q=Grandma's%20place&prefix=true")
	).json()) as { candidates: { name: string; match: string }[] };
	expect(found.candidates[0]).toMatchObject({ name: HOUSE, match: 'exact' });
});

test('no place is offered for creation when the typed name is already one', async () => {
	await open();
	await nameField().fill('Grandma’s house');
	await expect(option(HOUSE)).toBeVisible();
	await expect(option(m.places_create_typed.replace('{name}', 'Grandma’s house'))).toHaveCount(0);
	await nameField().fill('Grandma’s hous');
	await expect(option(HOUSE)).toBeVisible();
	await expect(option(m.places_create_typed.replace('{name}', 'Grandma’s hous'))).toBeVisible();
});

test('renaming a place updates its photos only when asked, and undo restores them', async () => {
	const rename = async (from: string, to: string) => {
		await page.goto('/places');
		await row(from)
			.getByRole('button', { name: new RegExp(m.places_edit) })
			.click();
		const dialog = page.getByRole('dialog');
		await dialog.getByLabel(m.places_name, { exact: true }).fill(to);
		await dialog.getByRole('button', { name: m.save, exact: true }).click();
	};
	const ask = page.getByRole('dialog').filter({ hasText: m.places_update_photos_one });
	const placeOf = async () => (await photoJson(request(), photo)).place_name;

	await createPlace('Rename house', 40.5, 10.5);
	await setPlace(request(), photo, {
		place_name: 'Rename house',
		latitude: 40.5,
		longitude: 10.5
	});
	await rename('Rename house', 'Omas Haus');
	await expect(ask).toBeVisible();
	await ask.getByRole('button', { name: m.check_cancel }).click();
	await expect(ask).toHaveCount(0);
	expect(await placeOf()).toBe('Rename house');

	await createPlace('Rename again', 41.5, 11.5);
	await setPlace(request(), photo, {
		place_name: 'Rename again',
		latitude: 41.5,
		longitude: 11.5
	});
	await rename('Rename again', 'Zweites Haus');
	await ask.getByRole('button', { name: m.places_update_confirm }).click();
	await expect.poll(placeOf).toBe('Zweites Haus');
	await page
		.getByRole('listitem')
		.filter({ hasText: m.places_updated_one })
		.getByRole('button', { name: m.photopage_undo })
		.click();
	await expect.poll(placeOf).toBe('Rename again');
});

test('a duplicate name is refused', async () => {
	await page.goto('/places');
	await page.getByRole('button', { name: m.places_new, exact: true }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByLabel(m.places_name, { exact: true }).fill('oma’s');
	await dialog.getByLabel(m.photopage_latitude, { exact: true }).fill('1');
	await dialog.getByLabel(m.photopage_longitude, { exact: true }).fill('2');
	await dialog.getByRole('button', { name: m.save, exact: true }).click();
	await expect(dialog.getByRole('alert')).toHaveText(m.error_place_name_taken);
});

async function setMap(enabled: boolean) {
	await page.goto('/admin/map');
	const toggle = page.getByRole('switch', { name: m.map_enabled });
	await expect(toggle).toBeVisible();
	if ((await toggle.isChecked()) !== enabled) await toggle.click();
	await page.getByRole('button', { name: m.save, exact: true }).click();
	await expect
		.poll(
			async () =>
				((await (await request().get('/api/v1/settings/map')).json()) as { enabled: boolean })
					.enabled
		)
		.toBe(enabled);
}

async function openPicker() {
	await open();
	await latitude().fill('');
	await longitude().fill('');
	await page.getByRole('button', { name: m.map_pick, exact: true }).click();
	const dialog = page.getByRole('dialog');
	await expect(dialog.getByText(m.map_unavailable, { exact: true })).toBeVisible();
	return dialog;
}

test('with the map off the picker still searches and takes coordinates', async () => {
	await setMap(false);
	try {
		const loaded: string[] = [];
		page.on('request', (r) => /maplibre/.test(r.url()) && loaded.push(r.url()));
		await open();
		await nameField().fill('Bei Oma');
		await latitude().fill('');
		await longitude().fill('');
		await page.getByRole('button', { name: m.map_pick, exact: true }).click();
		const dialog = page.getByRole('dialog');
		await expect(dialog.getByText(m.map_unavailable, { exact: true })).toBeVisible();
		const search = dialog.getByLabel(m.map_search, { exact: true });
		const use = dialog.getByRole('button', { name: m.map_use_point, exact: true });

		// an exact alias keeps the name of the field
		await search.fill("Oma's");
		await dialog.getByRole('button', { name: HOUSE }).click();
		await use.click();
		await expect(dialog).toHaveCount(0);
		await expect(nameField()).toHaveValue('Bei Oma');
		await expect(latitude()).toHaveValue('51.1');
		await expect(longitude()).toHaveValue('17');

		// a prefix match takes the name that matched
		await page.getByRole('button', { name: m.map_pick, exact: true }).click();
		await search.fill('Grand');
		await dialog.getByRole('button', { name: HOUSE }).click();
		await use.click();
		await expect(dialog).toHaveCount(0);
		await expect(nameField()).toHaveValue(HOUSE);
		await expect(latitude()).toHaveValue('51.1');

		// a pair in the search box sets the point and leaves the name alone
		await page.getByRole('button', { name: m.map_pick, exact: true }).click();
		await search.fill('48.2, 16.37');
		await use.click();
		await expect(dialog).toHaveCount(0);
		await expect(nameField()).toHaveValue(HOUSE);
		await expect(latitude()).toHaveValue('48.2');
		await expect(longitude()).toHaveValue('16.37');
		expect(loaded).toEqual([]);
	} finally {
		await setMap(true);
	}
});

async function useTypedPoint(dialog: Locator) {
	await dialog.getByLabel(m.photopage_latitude, { exact: true }).fill('12.5');
	await dialog.getByLabel(m.photopage_longitude, { exact: true }).fill('-3');
	await dialog.getByRole('button', { name: m.map_use_point, exact: true }).click();
	await expect(dialog).toHaveCount(0);
	await expect(latitude()).toHaveValue('12.5');
	await expect(longitude()).toHaveValue('-3');
}

test('a failing map import falls back', async () => {
	let hits = 0;
	await page.route('**/*maplibre*', (route) => {
		hits++;
		return route.abort();
	});
	try {
		const dialog = await openPicker();
		// the note is announced: it appears in a status region
		await expect(dialog.getByRole('status').getByText(m.map_unavailable)).toBeVisible();
		expect(hits).toBeGreaterThan(0);
		await useTypedPoint(dialog);
	} finally {
		await page.unroute('**/*maplibre*');
	}
});

test('a map script that fails to load falls back', async () => {
	await open();
	let hits = 0;
	// the library is a lazy chunk with a hashed name: found by what is in it
	await page.route('**/_app/immutable/chunks/*.js', async (route) => {
		const response = await route.fetch();
		if (!(await response.text()).includes('maplibregl-canvas')) return route.fulfill({ response });
		hits++;
		return route.abort();
	});
	try {
		await page.getByRole('button', { name: m.map_pick, exact: true }).click();
		const dialog = page.getByRole('dialog');
		await expect(dialog.getByText(m.map_unavailable, { exact: true })).toBeVisible();
		expect(hits).toBeGreaterThan(0);
		await useTypedPoint(dialog);
	} finally {
		await page.unroute('**/_app/immutable/chunks/*.js');
	}
});

const CORS = { 'access-control-allow-origin': '*' };
const TILE_STYLE = {
	version: 8,
	sources: { s: { type: 'vector', tiles: ['https://tiles.test/{z}/{x}/{y}.pbf'] } },
	layers: [
		{ id: 'bg', type: 'background', paint: { 'background-color': '#f0e8c0' } },
		{ id: 'l', type: 'line', source: 's', 'source-layer': 'x' }
	]
};

// The picker with the map on and its style at tiles.test, answered by `answer`.
async function withStyle(
	answer: (url: string) => { status: number; body: string },
	run: () => Promise<void>
) {
	const url = (await (await request().get('/api/v1/settings/map')).json()) as {
		light_style: string;
		dark_style: string;
	};
	const set = (data: object) =>
		request().put('/api/v1/settings/map', { headers: HEADERS, data: { enabled: true, ...data } });
	expect(
		(
			await set({
				light_style: 'https://tiles.test/style.json',
				dark_style: 'https://tiles.test/style.json'
			})
		).ok()
	).toBe(true);
	await page.route('https://tiles.test/**', (route) => {
		const { status, body } = answer(route.request().url());
		return route.fulfill({ status, headers: CORS, contentType: 'application/json', body });
	});
	try {
		await run();
	} finally {
		await page.unroute('https://tiles.test/**');
		await set({ light_style: url.light_style, dark_style: url.dark_style });
	}
}

test('a tile that fails keeps the map, and the pin is a 44 px target', async () => {
	const tiles: string[] = [];
	await withStyle(
		(url) => {
			if (url.endsWith('/style.json')) return { status: 200, body: JSON.stringify(TILE_STYLE) };
			tiles.push(url);
			return { status: 404, body: '' };
		},
		async () => {
			await open();
			await latitude().fill('');
			await longitude().fill('');
			await page.getByRole('button', { name: m.map_pick, exact: true }).click();
			const dialog = page.getByRole('dialog');
			const canvas = dialog.locator('canvas.maplibregl-canvas');
			await expect(canvas).toBeVisible({ timeout: 30_000 });
			await expect.poll(() => tiles.length, { timeout: 15_000 }).toBeGreaterThan(0);
			await page.waitForTimeout(1_000);
			await expect(dialog.getByText(m.map_unavailable, { exact: true })).toHaveCount(0);
			await expect(canvas).toBeVisible();

			const box = (await canvas.boundingBox())!;
			await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
			const pin = (await dialog.locator('.maplibregl-marker').boundingBox())!;
			expect(pin.width).toBeGreaterThanOrEqual(44);
			expect(pin.height).toBeGreaterThanOrEqual(44);
			await dialog.getByRole('button', { name: m.map_use_point, exact: true }).click();
			await expect(dialog).toHaveCount(0);
			await expect(latitude()).toHaveValue('50');
		}
	);
});

test('a style that fails to load falls back', async () => {
	const asked: string[] = [];
	await withStyle(
		(url) => {
			asked.push(url);
			return { status: 404, body: '{}' };
		},
		async () => {
			const dialog = await openPicker();
			await expect(dialog.getByRole('status').getByText(m.map_unavailable)).toBeVisible();
			expect(asked.length).toBeGreaterThan(0);
			await expect(dialog.locator('canvas')).toHaveCount(0);
			await useTypedPoint(dialog);
		}
	);
});

test('only https styles are saved', async () => {
	await page.goto('/admin/map');
	const light = page.getByLabel(m.map_light_style, { exact: true });
	const saved = await light.inputValue();
	await light.fill('http://x/style.json');
	await page.getByRole('button', { name: m.save, exact: true }).click();
	await expect(
		page.getByRole('alert').filter({ hasText: m.error_style_url_not_https })
	).toBeVisible();
	const now = (await (await request().get('/api/v1/settings/map')).json()) as {
		light_style: string;
	};
	expect(now.light_style).toBe(saved);
	expect(now.light_style).toMatch(/^https:\/\//);
});
