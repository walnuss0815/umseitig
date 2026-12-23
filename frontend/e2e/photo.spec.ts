import { readFileSync } from 'node:fs';
import { extname, join } from 'node:path';
import {
	expect,
	test,
	type APIRequestContext,
	type Browser,
	type Locator,
	type Page,
	type Route,
	type TestInfo
} from '@playwright/test';
import { PHONE } from './library';

type Messages = Record<string, string>;

const load = (locale: string) =>
	JSON.parse(readFileSync(`messages/${locale}.json`, 'utf8')) as Messages;
const messages = { en: load('en'), de: load('de') };

const PASSWORD = 'correct-horse-battery';
const HEADERS = { 'X-Umseitig': '1' };
const ALBUM = 'Photo page';
const NAV_ALBUM = 'Photo neighbours';
const MIME: Record<string, string> = {
	'.jpg': 'image/jpeg',
	'.png': 'image/png',
	'.tif': 'image/tiff'
};

const scan = (file: string, as: string) => ({
	name: as,
	mimeType: MIME[extname(file)],
	buffer: readFileSync(join(process.env.SCANS_DIR ?? '', file))
});

test.describe.configure({ mode: 'serial' });
test.setTimeout(120_000);

let page: Page;
let m: Messages;
// a photo with a back, and the three photos of the neighbour album in grid order
let withBack = '';
let albumId = '';
let navAlbumId = '';
let nav: string[] = [];

async function signIn(request: APIRequestContext, username: string) {
	const response = await request.post('/api/v1/auth/login', {
		headers: HEADERS,
		data: { username, password: PASSWORD }
	});
	expect(response.ok()).toBe(true);
}

async function signedIn(browser: Browser, testInfo: TestInfo, username: string) {
	const { baseURL, locale } = testInfo.project.use;
	const context = await browser.newContext({ baseURL, locale });
	await signIn(context.request, username);
	return context.newPage();
}

async function upload(album: string, mode: string, files: ReturnType<typeof scan>[]) {
	await page.goto('/import/upload');
	await page.getByLabel(m.import_album_name, { exact: true }).fill(album);
	await page.getByLabel(m.import_mode, { exact: true }).click();
	await page.getByRole('option', { name: mode, exact: true }).click();
	await page.locator('input[type=file]').setInputFiles(files);
	await page.getByRole('button', { name: m.upload_submit }).click();
	await expect(page).toHaveURL(/\/import\/sessions\/[0-9a-f-]+$/, { timeout: 60_000 });
}

async function albumIdOf(name: string) {
	const albums = (await (await page.request.get('/api/v1/albums')).json()) as {
		id: string;
		name: string;
	}[];
	return albums.find((album) => album.name === name)!.id;
}

async function photosOf(album: string) {
	const list = (await (await page.request.get(`/api/v1/photos?album_id=${album}`)).json()) as {
		items: { id: string }[];
	};
	return list.items.map((item) => item.id);
}

type PhotoJson = {
	version: number;
	caption: string | null;
	date_text: string | null;
	date_value: string | null;
	front: { rotation: number };
	back: { rotation: number } | null;
	back_names: string | null;
	own_description: string | null;
	origin_album_id: string | null;
	tags: { name: string }[];
	albums: { name: string }[];
};

const photoJson = async (request: APIRequestContext, id: string) =>
	(await (await request.get(`/api/v1/photos/${id}`)).json()) as PhotoJson;

const heading = (p: Page) => p.getByRole('heading', { name: m.photopage_title, level: 1 });
const field = (p: Page, label: string) => p.getByLabel(label, { exact: true });
const save = (p: Page) => p.getByTestId('save');
const saved = (p: Page) => p.getByText(m.photopage_saved, { exact: true });

async function open(p: Page, id: string, query = '') {
	await p.goto(`/photos/${id}${query}`);
	await expect(heading(p)).toBeVisible();
}

// The preview on screen: its version and the size of the picture.
const shown = (img: Locator) =>
	img.evaluate((el: HTMLImageElement) => ({
		version: Number(el.dataset.version),
		width: el.naturalWidth,
		height: el.naturalHeight
	}));

// Waits until the preview shows `version` and the picture is loaded.
async function previewAt(img: Locator, version: number) {
	await expect(img).toHaveAttribute('data-version', String(version), { timeout: 30_000 });
	await expect.poll(async () => (await shown(img)).width, { timeout: 15_000 }).toBeGreaterThan(0);
	return shown(img);
}

test.beforeAll(async ({ browser }, testInfo) => {
	const { baseURL, locale } = testInfo.project.use;
	const language = locale?.startsWith('de') ? 'de' : 'en';
	m = messages[language];
	const context = await browser.newContext({ baseURL, locale });
	const setup = await context.request.get('/api/v1/setup');
	if (((await setup.json()) as { needed: boolean }).needed) {
		const created = await context.request.post('/api/v1/setup', {
			headers: HEADERS,
			data: {
				username: 'admin',
				display_name: 'Admin',
				language,
				password: PASSWORD
			}
		});
		expect(created.status()).toBe(201);
	}
	await signIn(context.request, 'admin');
	for (const [username, role] of [['photoviewer', 'viewer']]) {
		await context.request.post('/api/v1/users', {
			headers: HEADERS,
			data: {
				username,
				display_name: username,
				role,
				language,
				password: PASSWORD
			}
		});
	}
	page = await context.newPage();
});

test.afterAll(async () => {
	await page.context().close();
});

test('photos arrive through an import', async () => {
	await upload(ALBUM, m.import_mode_scan_order, [
		// a scan the import leaves uncropped: the edits below count versions from 0
		scan('front-1.png', 'p1.png'),
		scan('back-1.png', 'p2.png')
	]);
	albumId = await albumIdOf(ALBUM);
	await expect.poll(async () => (await photosOf(albumId)).length, { timeout: 20_000 }).toBe(1);
	withBack = (await photosOf(albumId))[0];
	expect((await photoJson(page.request, withBack)).back).not.toBeNull();
	expect((await photoJson(page.request, withBack)).origin_album_id).toBe(albumId);

	await upload(NAV_ALBUM, m.import_mode_fronts_only, [
		scan('front-0.jpg', 'n1.jpg'),
		scan('front-1.png', 'n2.png'),
		scan('front-2.tif', 'n3.tif')
	]);
	navAlbumId = await albumIdOf(NAV_ALBUM);
	await expect.poll(async () => (await photosOf(navAlbumId)).length, { timeout: 20_000 }).toBe(3);
	nav = await photosOf(navAlbumId);
});

test('an unknown photo is not found', async () => {
	await page.goto('/photos/00000000-0000-4000-8000-000000000000');
	await expect(page.getByRole('heading', { name: '404' })).toBeVisible();
	// an id that is no id at all is not found either
	await page.goto('/photos/not-an-id');
	await expect(page.getByRole('heading', { name: '404' })).toBeVisible();
});

test('fields are edited, interpreted and saved', async () => {
	await open(page, withBack);
	await expect(save(page)).toBeDisabled();

	// the date is read while typing
	const date = field(page, m.photopage_field_date);
	const hint = page.getByTestId('date-hint');
	await date.fill('Sommer 74');
	await expect(hint).toContainText('Sommer 74 → ');
	await expect(hint).toContainText(m.photopage_date_understood_approximate.split('{date}')[1]);
	await date.fill('31.2.74');
	await expect(hint).toHaveText(m.error_invalid_date);
	await expect(save(page)).toBeDisabled();
	await date.fill('Sommer 74');
	await expect(hint).toContainText('Sommer 74 → ');

	await field(page, m.photopage_field_own_description).fill('Oma am See');
	await field(page, m.photopage_field_back_text).fill('Garmisch, Sommer 74');
	await field(page, m.photopage_field_back_names).fill('Oma\nOpa');
	await field(page, m.photopage_field_caption).fill('Two people at a lake');
	await field(page, m.photopage_place_name).fill('Eibsee');
	await field(page, m.photopage_latitude).fill('47,57');
	await expect(page.getByText(m.bulk_place_pair)).toBeVisible();
	await expect(save(page)).toBeDisabled();
	await field(page, m.photopage_longitude).fill('10.99');
	await expect(page.getByText(m.bulk_place_pair)).toHaveCount(0);

	const tags = page.getByRole('combobox', { name: m.photopage_field_tags, exact: true });
	await tags.fill('Family');
	await page
		.getByRole('option', { name: m.photopage_tag_create.replace('{name}', 'Family') })
		.click();
	await tags.fill('Lake');
	await tags.press('Enter');
	await expect(
		page.getByRole('list', { name: m.photopage_field_tags }).getByRole('listitem')
	).toHaveCount(2);

	// the photo came in with this album
	await expect(page.getByTestId('album-chip')).toContainText([ALBUM]);
	await expect(page.getByText(m.photopage_unsaved)).toBeVisible();

	await save(page).click();
	await expect(saved(page)).toBeVisible();
	await expect(save(page)).toBeDisabled();

	const photo = await photoJson(page.request, withBack);
	expect(photo).toMatchObject({
		own_description: 'Oma am See',
		back_text: 'Garmisch, Sommer 74',
		back_names: 'Oma\nOpa',
		caption: 'Two people at a lake',
		place_name: 'Eibsee',
		latitude: 47.57,
		longitude: 10.99,
		date_text: 'Sommer 74',
		date_precision: 'season',
		date_approximate: true
	});
	expect(photo.date_value).toMatch(/^1974-06-01/);
	expect(photo.tags.map((tag: { name: string }) => tag.name).sort()).toEqual(['Family', 'Lake']);
	expect(photo.albums.map((album: { name: string }) => album.name)).toEqual([ALBUM]);

	// a saved date is read back from the photo, the server is asked again only for new text
	let parsed = 0;
	await page.route('**/api/v1/dates/parse', async (route) => {
		parsed++;
		await route.continue();
	});
	await page.reload();
	await expect(heading(page)).toBeVisible();
	await expect(date).toHaveValue('Sommer 74');
	await expect(hint).toContainText('Sommer 74 → ');
	await expect(hint).toContainText(m.photopage_date_understood_approximate.split('{date}')[1]);
	await date.fill('Sommer 75');
	await expect(hint).toContainText('Sommer 75 → ');
	expect(parsed).toBe(1);
	await date.fill('Sommer 74');
	await expect(hint).toContainText('Sommer 74 → ');
	expect(parsed).toBe(1);
	await page.unroute('**/api/v1/dates/parse');
	await expect(field(page, m.photopage_field_back_names)).toHaveValue('Oma\nOpa');
	await expect(field(page, m.photopage_latitude)).toHaveValue('47.57');
	await expect(page.getByRole('list', { name: m.photopage_field_tags })).toContainText('Family');
});

test('a year-less date is offered with the year of the album', async () => {
	const album = (await (await page.request.get(`/api/v1/albums/${albumId}`)).json()) as {
		version: number;
	};
	const patched = await page.request.patch(`/api/v1/albums/${albumId}`, {
		headers: HEADERS,
		data: { period_text: '1974', version: album.version }
	});
	expect(patched.ok()).toBe(true);

	await open(page, withBack);
	const date = field(page, m.photopage_field_date);
	await date.fill('13.5.');
	await expect(page.getByTestId('date-hint')).toContainText(m.error_no_year);
	await page.getByRole('button', { name: /13/ }).click();
	await expect(date).toHaveValue('1974-05-13');
	await expect(page.getByTestId('date-hint')).toContainText('1974-05-13 → ');
	await save(page).click();
	await expect(saved(page)).toBeVisible();
	expect((await photoJson(page.request, withBack)).date_value).toMatch(/^1974-05-13/);
});

test('front and back are rotated and cropped separately', async () => {
	await open(page, withBack);
	const front = page.getByTestId('front-preview');
	const back = page.getByTestId('back-preview');
	const frontCard = page.getByTestId('front-card');
	const backCard = page.getByTestId('back-card');

	const front0 = await previewAt(front, 0);
	const back0 = await previewAt(back, 0);
	expect(front0.width).toBeLessThan(front0.height);

	// the picture stays and says so until the new render is there
	let release!: () => void;
	const gate = new Promise<void>((resolve) => (release = resolve));
	await page.route(/\/sides\/[0-9a-f-]+\/preview\/2048\?v=1$/, async (route) => {
		await gate;
		await route.continue();
	});
	await frontCard.getByRole('button', { name: m.photopage_rotate_right }).click();
	await expect(page.getByTestId('front-preview-pending')).toBeVisible();
	await expect(frontCard.getByTestId('front-state')).toHaveText(
		m.photopage_rotation.replace('{degrees}', '90')
	);
	release();
	const front1 = await previewAt(front, 1);
	await page.unroute(/\/sides\/[0-9a-f-]+\/preview\/2048\?v=1$/);
	await expect(page.getByTestId('front-preview-pending')).toHaveCount(0);
	expect([front1.width, front1.height]).toEqual([front0.height, front0.width]);
	expect((await shown(back)).version).toBe(0);

	// a crop of the back with the keyboard: the left fifth goes
	await backCard.getByRole('button', { name: m.photopage_crop }).click();
	for (const corner of [0, 3]) {
		const handle = page.getByTestId(`back-handle-${corner}`);
		await expect(handle).toBeVisible({ timeout: 20_000 });
		await handle.press('Shift+ArrowRight');
		await handle.press('Shift+ArrowRight');
	}
	await expect(page.getByTestId('back-handle-0')).toHaveAttribute('style', /left: 20%/);
	await backCard.getByRole('button', { name: m.photopage_crop_save }).click();
	const back1 = await previewAt(back, 1);
	expect(back1.width).toBeGreaterThan(back0.width * 0.75);
	expect(back1.width).toBeLessThan(back0.width * 0.85);
	expect(back1.height).toBe(back0.height);
	expect((await shown(front)).version).toBe(1);

	await backCard.getByRole('button', { name: m.photopage_rotate_right }).click();
	const back2 = await previewAt(back, 2);
	expect([back2.width, back2.height]).toEqual([back1.height, back1.width]);
	expect((await shown(front)).version).toBe(1);

	// the editor shows the picture turned like the side; Escape closes it and the focus comes back
	const backCrop = backCard.getByRole('button', { name: m.photopage_crop });
	await backCrop.click();
	const raw = page.getByTestId('back-raw');
	await expect(raw).toBeVisible({ timeout: 20_000 });
	await expect(page.getByTestId('back-unrotated')).toHaveCount(0);
	const natural = await raw.evaluate((el: HTMLImageElement) => el.naturalWidth / el.naturalHeight);
	const turned = (await page.getByTestId('back-box').boundingBox())!;
	expect(turned.width / turned.height).toBeCloseTo(1 / natural, 1);
	await page.keyboard.press('Escape');
	await expect(page.getByTestId('back-handle-0')).toHaveCount(0);
	await expect(backCrop).toBeFocused();
	await previewAt(back, 2);

	// the front turns back and gets a crop by dragging two corners
	await frontCard.getByRole('button', { name: m.photopage_rotate_left }).click();
	const front2 = await previewAt(front, 2);
	expect([front2.width, front2.height]).toEqual([front0.width, front0.height]);

	await frontCard.getByRole('button', { name: m.photopage_crop }).click();
	const image = page.getByTestId('front-raw');
	await expect(image).toBeVisible({ timeout: 20_000 });
	// the mouse does not scroll: put the image where the sticky header does not cover a corner
	await image.evaluate((el) => el.scrollIntoView({ block: 'center' }));
	const box = (await image.boundingBox())!;
	for (const [corner, y] of [
		[1, 0.1],
		[2, 0.9]
	] as const) {
		const handle = (await page.getByTestId(`front-handle-${corner}`).boundingBox())!;
		await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2);
		await page.mouse.down();
		await page.mouse.move(box.x + box.width * 0.6, box.y + box.height * y, { steps: 5 });
		await expect(page.getByTestId('front-loupe')).toBeVisible();
		await page.mouse.up();
		await expect(page.getByTestId('front-loupe')).toHaveCount(0);
	}
	await expect(page.getByTestId('front-handle-1')).toHaveAttribute('style', /left: 60%/);
	await frontCard.getByRole('button', { name: m.photopage_crop_save }).click();
	const front3 = await previewAt(front, 3);
	await expect(frontCard.getByRole('button', { name: m.photopage_crop })).toBeFocused();
	expect(front3.width).toBeLessThan(front0.width * 0.8);
	expect((await shown(back)).version).toBe(2);

	// reset clears the crop again
	await frontCard.getByRole('button', { name: m.photopage_crop }).click();
	await expect(page.getByTestId('front-handle-1')).toHaveAttribute('style', /left: 60%/, {
		timeout: 20_000
	});
	await frontCard.getByRole('button', { name: m.photopage_crop_reset }).click();
	await expect(page.getByTestId('front-handle-1')).toHaveAttribute('style', /left: 100%/);
	await frontCard.getByRole('button', { name: m.photopage_crop_save }).click();
	const front4 = await previewAt(front, 4);
	expect([front4.width, front4.height]).toEqual([front0.width, front0.height]);
});

test('a rotated side is cropped as it is seen', async () => {
	// the back is turned by 90° from the test before: crop away the left fifth as it is seen
	const card = page.getByTestId('back-card');
	const back = page.getByTestId('back-preview');
	await expect(card).toBeVisible();
	const before = await shown(back);
	await card.getByRole('button', { name: m.photopage_crop }).click();
	// the handles seen on the left are the stored corners 3 (top left seen) and 2 (bottom left seen)
	for (const corner of [3, 2]) {
		const handle = page.getByTestId(`back-handle-${corner}`);
		await expect(handle).toBeVisible({ timeout: 20_000 });
		if (corner === 3) {
			// a focused corner has a round loupe of about 3x, inside the crop box
			await handle.focus();
			const loupe = page.getByTestId('back-loupe');
			await expect(loupe).toBeVisible();
			const raw = (await page.getByTestId('back-raw').boundingBox())!;
			const zoomed = (await loupe.locator('img').boundingBox())!;
			const box = (await page.getByTestId('back-box').boundingBox())!;
			const ring = (await loupe.boundingBox())!;
			// both are turned the same way, so their boxes compare as they are
			expect(zoomed.width).toBeGreaterThan(raw.width * 2.85);
			expect(zoomed.width).toBeLessThan(raw.width * 3.15);
			expect(ring.x).toBeGreaterThanOrEqual(box.x);
			expect(ring.x + ring.width).toBeLessThanOrEqual(box.x + box.width + 1);
			expect(ring.y).toBeGreaterThanOrEqual(box.y);
			expect(ring.y + ring.height).toBeLessThanOrEqual(box.y + box.height + 1);
		}
		await expect(handle).toHaveAccessibleName(
			new RegExp(corner === 3 ? m.photopage_crop_top_left : m.photopage_crop_bottom_left)
		);
		await handle.press('Shift+ArrowRight');
		await handle.press('Shift+ArrowRight');
	}
	await page.keyboard.press('Tab'); // out of the handles
	await page.keyboard.press('Tab');
	await expect(page.getByTestId('back-loupe')).toHaveCount(0);
	await card.getByRole('button', { name: m.photopage_crop_save }).click();
	const after = await previewAt(back, before.version + 1);
	// the width as seen shrinks to about 80 %, the height stays
	expect(after.width).toBeGreaterThan(before.width * 0.75);
	expect(after.width).toBeLessThan(before.width * 0.85);
	expect(after.height).toBe(before.height);

	// reset the crop of the back
	await card.getByRole('button', { name: m.photopage_crop }).click();
	await expect(page.getByTestId('back-handle-0')).toBeVisible({ timeout: 20_000 });
	await card.getByRole('button', { name: m.photopage_crop_reset }).click();
	await card.getByRole('button', { name: m.photopage_crop_save }).click();
	await previewAt(back, before.version + 2);
});

const fits = (p: Page) =>
	p.evaluate(() => document.scrollingElement!.scrollHeight <= window.innerHeight);

test('the photo page fits the screen, the back under the front', async () => {
	for (const size of [
		{ width: 1280, height: 800 },
		{ width: 1024, height: 720 }
	]) {
		await page.setViewportSize(size);
		await open(page, withBack);
		await expect(page.getByTestId('toggle-back')).toHaveCount(0);
		await expect(page.getByTestId('back-preview')).toBeVisible({ timeout: 30_000 });
		expect(await fits(page), `${size.width}×${size.height}`).toBe(true);
		const front = (await page.getByTestId('front-card').boundingBox())!;
		const back = (await page.getByTestId('back-card').boundingBox())!;
		expect(back.y).toBeGreaterThanOrEqual(front.y + front.height - 1);
		for (const id of ['front-preview', 'back-preview', 'save', 'previous', 'next'])
			await expect(page.getByTestId(id)).toBeInViewport({ ratio: 1 });
	}
	await page.setViewportSize({ width: 1280, height: 800 });
});

test('the side panel tabs load when opened and stay in the URL', async () => {
	const tabs = page.getByRole('tablist', { name: m.photopage_tabs });
	// number keys act only while Details is open: the year-less date offer (album period 1974,
	// set by "a year-less date is offered …") is not taken from another tab
	await open(page, withBack);
	const date = field(page, m.photopage_field_date);
	const before = await date.inputValue();
	await date.fill('13.5.');
	await expect(page.getByTestId('date-hint').getByRole('button')).toHaveAttribute(
		'aria-keyshortcuts',
		'1'
	);
	await tabs.getByRole('tab', { name: m.photopage_tab_quality }).click();
	await page.locator('body').press('1');
	await expect(date).toHaveValue('13.5.');
	await tabs.getByRole('tab', { name: m.photopage_fields }).click();
	await page.locator('body').press('1');
	await expect(date).toHaveValue('1974-05-13');
	await date.fill(before);

	const asked: string[] = [];
	page.on(
		'request',
		(r) => /\/(history|export-preview)$/.test(new URL(r.url()).pathname) && asked.push(r.url())
	);
	await open(page, nav[0], `?album_id=${navAlbumId}`);
	await expect(tabs.getByRole('tab', { name: m.photopage_fields })).toHaveAttribute(
		'aria-selected',
		'true'
	);
	expect(asked).toEqual([]);
	await tabs.getByRole('tab', { name: m.photopage_tab_quality }).click();
	await expect(page).toHaveURL(/#quality$/);
	await expect(page.getByTestId('quality-panel')).toBeVisible();
	// this photo has no date, so the preview lists no date tag, but it is loaded
	await expect(
		page.getByTestId('export-preview').getByRole('heading', { name: m.export_preview_tags })
	).toBeVisible();
	await page.reload();
	await expect(tabs.getByRole('tab', { name: m.photopage_tab_quality })).toHaveAttribute(
		'aria-selected',
		'true'
	);
	// the neighbours are known only when Next has its href
	await expect(page.getByTestId('next')).toHaveAttribute(
		'href',
		`/photos/${nav[1]}?album_id=${navAlbumId}#quality`
	);
	await page.keyboard.press('j');
	await expect(page).toHaveURL(new RegExp(`/photos/${nav[1]}\\?album_id=${navAlbumId}#quality$`));
	await expect(tabs.getByRole('tab', { name: m.photopage_tab_quality })).toHaveAttribute(
		'aria-selected',
		'true'
	);
	await tabs.getByRole('tab', { name: m.photopage_tab_quality }).focus();
	await page.keyboard.press('ArrowRight');
	await page.keyboard.press('Enter');
	await expect(page).toHaveURL(/#history$/);
	await expect(page.getByRole('heading', { name: m.photopage_history })).toBeVisible();
	page.removeAllListeners('request');
});

test('a viewer with #history sees the details and fetches no history', async ({
	browser
}, testInfo) => {
	const viewer = await signedIn(browser, testInfo, 'photoviewer');
	const asked: string[] = [];
	viewer.on(
		'request',
		(r) => /\/(history|export-preview)$/.test(new URL(r.url()).pathname) && asked.push(r.url())
	);
	await open(viewer, withBack, '#history');
	await expect(viewer.getByRole('tablist')).toHaveCount(0);
	await expect(field(viewer, m.photopage_field_caption)).toBeVisible();
	expect(asked).toEqual([]);
	await viewer.context().close();
});

test('a toast does not cover the Save button', async () => {
	const url = new RegExp(`/api/v1/photos/${withBack}$`);
	await page.route(url, (route) =>
		route.request().method() === 'PATCH'
			? route.fulfill({ status: 500, json: {} })
			: route.continue()
	);
	for (const size of [{ width: 1280, height: 800 }, PHONE]) {
		await page.setViewportSize(size);
		await open(page, withBack);
		const caption = field(page, m.photopage_field_caption);
		const before = await caption.inputValue();
		await caption.fill(`${before} x`);
		await save(page).scrollIntoViewIfNeeded();
		await save(page).click();
		const toast = page.locator('[data-sonner-toast]');
		await expect(toast).toBeVisible();
		const [t, s] = [(await toast.boundingBox())!, (await save(page).boundingBox())!];
		const apart =
			t.x + t.width <= s.x ||
			s.x + s.width <= t.x ||
			t.y + t.height <= s.y ||
			s.y + s.height <= t.y;
		expect(apart, `${size.width}×${size.height}`).toBe(true);
		await caption.fill(before);
		await expect(toast).toHaveCount(0, { timeout: 15_000 });
	}
	await page.unroute(url);
	await page.setViewportSize({ width: 1280, height: 800 });
});

test('previous and next keep their places', async () => {
	// while the neighbours are asked for, both wait disabled
	let release!: () => void;
	const gate = new Promise<void>((resolve) => (release = resolve));
	const asked: string[] = [];
	await page.route(/\/api\/v1\/photos\/[0-9a-f-]+\/neighbours\?/, async (route) => {
		asked.push(new URL(route.request().url()).search);
		await gate;
		await route.fallback();
	});
	await open(page, nav[1], `?album_id=${navAlbumId}`);
	for (const id of ['previous', 'next']) {
		await expect(page.getByTestId(id)).toHaveAttribute('aria-disabled', 'true');
		await expect(page.getByTestId(id)).not.toHaveAttribute('href');
	}
	await page.keyboard.press('j'); // the neighbours are not known yet
	await expect(page).toHaveURL(new RegExp(`/photos/${nav[1]}`));
	const place = async (id: string) => (await page.getByTestId(id).boundingBox())!;
	const waiting = { previous: await place('previous'), next: await place('next') };
	release();
	await page.unroute(/\/api\/v1\/photos\/[0-9a-f-]+\/neighbours\?/);
	await expect(page.getByTestId('next')).toHaveAttribute(
		'href',
		`/photos/${nav[2]}?album_id=${navAlbumId}`
	);
	// one request with the grid's filters, not the grid itself
	expect(asked).toEqual([`?album_id=${navAlbumId}`]);
	await expect(page.getByTestId('previous')).toHaveAttribute('href', /\/photos\//);
	// known and enabled: the same place as while waiting
	for (const id of ['previous', 'next'] as const) {
		const known = await place(id);
		for (const axis of ['x', 'y', 'width', 'height'] as const)
			expect(known[axis], `${id} ${axis}`).toBeCloseTo(waiting[id][axis], 0);
	}
	// the first photo: no previous, but the button is where it was in the middle
	const middle = { previous: await place('previous'), next: await place('next') };
	await page.getByTestId('previous').click();
	await expect(page).toHaveURL(new RegExp(`/photos/${nav[0]}`));
	const first = page.getByTestId('previous');
	await expect(page.getByTestId('next')).toHaveAttribute('href', /\/photos\//);
	await expect(first).toHaveAttribute('aria-disabled', 'true');
	await expect(first).not.toHaveAttribute('href');
	await expect(first).toHaveText(m.photopage_previous);
	expect((await place('previous')).x).toBeCloseTo(middle.previous.x, 0);
	await page.keyboard.press('k'); // nothing before the first photo
	await expect(page).toHaveURL(new RegExp(`/photos/${nav[0]}`));
	// the last photo: no next, but the button is where it was in the middle
	await open(page, nav[2], `?album_id=${navAlbumId}`);
	const last = page.getByTestId('next');
	await expect(page.getByTestId('previous')).toHaveAttribute('href', /\/photos\//);
	await expect(last).toHaveAttribute('aria-disabled', 'true');
	await expect(last).not.toHaveAttribute('href');
	await expect(last).toHaveText(m.photopage_next);
	expect((await place('next')).x).toBeCloseTo(middle.next.x, 0);
	await page.keyboard.press('j'); // nothing beyond the last photo
	await expect(page).toHaveURL(new RegExp(`/photos/${nav[2]}`));
});

test('a turn shows at once and quick turns are saved together', async () => {
	await page.setViewportSize({ width: 1280, height: 800 });
	await open(page, withBack);
	const card = page.getByTestId('front-card');
	const image = page.getByTestId('front-preview');
	await expect(image).toHaveAttribute('data-version', /^\d+$/);
	const before = await previewAt(image, (await shown(image)).version);
	const start = (await photoJson(page.request, withBack)).front.rotation;
	const patches: { rotation: number }[] = [];
	let release!: () => void;
	const gate = new Promise<void>((resolve) => (release = resolve));
	const sideUrl = /\/api\/v1\/sides\/[0-9a-f-]+$/;
	await page.route(sideUrl, async (route) => {
		if (route.request().method() === 'PATCH') {
			patches.push(route.request().postDataJSON() as { rotation: number });
			await gate;
		}
		await route.fallback();
	});
	const right = card.getByRole('button', { name: m.photopage_rotate_right });
	await right.click();
	await expect(image).toHaveAttribute('style', /rotate\(90deg\)/, { timeout: 1000 });
	// the turned picture keeps a size while the save waits (the frame must not shrink it)
	const steady = async () => {
		const first = (await image.boundingBox())!;
		await page.evaluate(async () => {
			for (let i = 0; i < 30; i++) await new Promise((r) => requestAnimationFrame(r));
		});
		const later = (await image.boundingBox())!;
		expect(first.height).toBeGreaterThan(100);
		expect(first.width).toBeGreaterThan(100);
		expect(later.height).toBeCloseTo(first.height, 0);
		expect(later.width).toBeCloseTo(first.width, 0);
	};
	await steady();
	await right.click();
	await right.click();
	await steady();
	await expect(card.getByTestId('front-state')).toHaveText(
		m.photopage_rotation.replace('{degrees}', String((start + 270) % 360))
	);
	await expect.poll(() => patches.length, { timeout: 3000 }).toBe(1);
	expect(patches[0].rotation).toBe((start + 270) % 360);
	// the new preview is asked for about every 500 ms
	const asked: number[] = [];
	page.on('request', (r) => /preview\/2048\?v=/.test(r.url()) && asked.push(Date.now()));
	release();
	await previewAt(image, before.version + 1);
	await expect(image).not.toHaveAttribute('style', /rotate\((90|180|270)deg\)/);
	expect(patches).toHaveLength(1);
	expect(Math.max(0, ...asked.slice(1).map((t, i) => t - asked[i]))).toBeLessThan(1500);
	await page.unroute(sideUrl);
	// turn back, so the later tests find the photo as before
	await right.click();
	await previewAt(image, before.version + 2);
	expect((await photoJson(page.request, withBack)).front.rotation).toBe(start);
});

test('a turn right before leaving the photo is still saved', async () => {
	await open(page, withBack);
	const start = (await photoJson(page.request, withBack)).front.rotation;
	await page
		.getByTestId('front-card')
		.getByRole('button', { name: m.photopage_rotate_right })
		.click();
	const leave = page
		.locator(
			'[data-testid=next]:not([aria-disabled=true]), [data-testid=previous]:not([aria-disabled=true])'
		)
		.first();
	await expect(leave).toHaveAttribute('href', /\/photos\//);
	await leave.click(); // within a second, before the queued save
	await expect
		.poll(async () => (await photoJson(page.request, withBack)).front.rotation)
		.toBe((start + 90) % 360);
	// turn it back
	await open(page, withBack);
	await page
		.getByTestId('front-card')
		.getByRole('button', { name: m.photopage_rotate_left })
		.click();
	await expect
		.poll(async () => (await photoJson(page.request, withBack)).front.rotation)
		.toBe(start);
});

const rotation = (degrees: number) =>
	m.photopage_rotation.replace('{degrees}', String(((degrees % 360) + 360) % 360));

test('both sides turned within a second are both saved', async () => {
	await open(page, withBack);
	const turn = async (side: string, name: string) =>
		page.getByTestId(`${side}-card`).getByRole('button', { name }).click();
	const before = await photoJson(page.request, withBack);
	// both saves leave with the same photo version; the second one is refused as stale
	const held: Route[] = [];
	const sideUrl = /\/api\/v1\/sides\/[0-9a-f-]+$/;
	await page.route(sideUrl, async (route) => {
		if (route.request().method() !== 'PATCH' || held.length >= 2) return route.fallback();
		held.push(route);
		if (held.length < 2) return;
		const first = await held[0].fetch();
		await held[0].fulfill({ response: first });
		await held[1].continue();
	});
	let refused = 0;
	page.on('response', (r) => {
		if (r.request().method() === 'PATCH' && sideUrl.test(r.url()) && r.status() === 409) refused++;
	});
	await turn('front', m.photopage_rotate_right);
	await turn('back', m.photopage_rotate_right);
	await expect
		.poll(async () => {
			const now = await photoJson(page.request, withBack);
			return [now.front.rotation, now.back!.rotation];
		})
		.toEqual([(before.front.rotation + 90) % 360, (before.back!.rotation + 90) % 360]);
	expect(refused).toBe(1);
	await expect(page.getByText(m.error_version_conflict_side)).toHaveCount(0);
	await page.unroute(sideUrl);
	// turn both back
	await turn('front', m.photopage_rotate_left);
	await turn('back', m.photopage_rotate_left);
	await expect
		.poll(async () => {
			const now = await photoJson(page.request, withBack);
			return [now.front.rotation, now.back!.rotation];
		})
		.toEqual([before.front.rotation, before.back!.rotation]);
});

test('a waiting turn does not ask within the app, but when the tab is closed', async () => {
	await open(page, withBack);
	const start = (await photoJson(page.request, withBack)).front.rotation;
	const rotationNow = async () => (await photoJson(page.request, withBack)).front.rotation;
	const card = page.getByTestId('front-card');
	const dialogs: string[] = [];
	page.on('dialog', (dialog) => {
		dialogs.push(dialog.type());
		void dialog.dismiss();
	});
	await card.getByRole('button', { name: m.photopage_rotate_right }).click();
	const leave = page
		.locator(
			'[data-testid=next]:not([aria-disabled=true]), [data-testid=previous]:not([aria-disabled=true])'
		)
		.first();
	await expect(leave).toHaveAttribute('href', /\/photos\//);
	await leave.click();
	await expect(page).not.toHaveURL(new RegExp(`/photos/${withBack}`));
	await expect.poll(rotationNow).toBe((start + 90) % 360);
	expect(dialogs).toEqual([]);

	// closing the tab asks while a turn waits, and the turn is saved on the way
	await open(page, withBack);
	await page
		.getByTestId('front-card')
		.getByRole('button', { name: m.photopage_rotate_left })
		.click();
	await page.close({ runBeforeUnload: true });
	await expect.poll(() => dialogs).toEqual(['beforeunload']);
	await expect.poll(rotationNow).toBe(start);
	page.removeAllListeners('dialog');
});

test('the keys go to the neighbours and back to the library', async () => {
	const query = `?album_id=${navAlbumId}`;
	const url = (id: string) => new RegExp(`/photos/${id}\\?album_id=${navAlbumId}$`);
	const ready = (id: string) =>
		expect(page.getByTestId(id)).not.toHaveAttribute('aria-disabled', 'true');
	await open(page, nav[1], query);
	await ready('next');
	await page.keyboard.press('j');
	await expect(page).toHaveURL(url(nav[2]));
	await ready('previous');
	await page.keyboard.press('k');
	await expect(page).toHaveURL(url(nav[1]));
	await ready('next');
	await page.keyboard.press('ArrowRight');
	await expect(page).toHaveURL(url(nav[2]));
	await ready('previous');
	await page.keyboard.press('ArrowLeft');
	await expect(page).toHaveURL(url(nav[1]));
	await page.keyboard.press('Escape');
	await expect(page).toHaveURL(new RegExp(`/\\?album_id=${navAlbumId}$`));
});

test('every editor shortcut works, keyboard only', async () => {
	await open(page, withBack);
	const own = page.url();
	const back = (await photoJson(page.request, withBack)).back!.rotation;
	await page.keyboard.press('b');
	await expect(page.getByTestId('back-card')).toHaveAttribute('aria-current', 'true');
	await page.keyboard.press('r');
	await expect(page.getByTestId('back-state')).toHaveText(rotation(back + 90));
	await page.keyboard.press('Shift+R');
	await expect(page.getByTestId('back-state')).toHaveText(rotation(back));
	await page.keyboard.press('b');
	await expect(page.getByTestId('front-card')).toHaveAttribute('aria-current', 'true');
	await page.keyboard.press('c');
	await expect(page.getByTestId('front-handle-0')).toBeVisible({ timeout: 20_000 });
	// Escape closes the crop first and stays on the page; the other keys wait for it
	const frontTurn = (await photoJson(page.request, withBack)).front.rotation;
	await page.keyboard.press('r');
	await expect(page.getByTestId('front-box')).toBeVisible();
	await expect(page.getByTestId('front-state')).toHaveText(rotation(frontTurn));
	await page.keyboard.press('Escape');
	await expect(page.getByTestId('front-handle-0')).toHaveCount(0);
	await expect(page).toHaveURL(own);
	await page.keyboard.press('?');
	await expect(page.getByTestId('key-help')).toContainText(m.key_crop);
	await page.keyboard.press('?');
	await expect(page.getByTestId('key-help')).toHaveCount(0);
	await page.keyboard.press('Escape');
	await expect(page).toHaveURL(/\/(\?.*)?$/);
	await expect(page).not.toHaveURL(/photos/);
});

test('keys do nothing while typing', async () => {
	await open(page, withBack);
	const own = page.url();
	const caption = field(page, m.photopage_field_caption);
	const before = await caption.inputValue();
	await caption.fill('jkbrc?');
	await expect(page).toHaveURL(own);
	await expect(page.getByTestId('front-state')).toHaveText(
		rotation((await photoJson(page.request, withBack)).front.rotation)
	);
	await expect(page.getByTestId('key-help')).toHaveCount(0);
	const albums = page.getByRole('combobox', { name: m.photopage_field_albums, exact: true });
	await albums.press('j');
	await expect(albums).toHaveValue('j');
	await expect(page).toHaveURL(own);
	await albums.press('Escape'); // closes the list, does not leave
	await expect(page).toHaveURL(own);
	await albums.fill('');
	await caption.fill(before);
});

test('keys do nothing while a menu is open', async () => {
	await open(page, withBack);
	const own = page.url();
	const turn = (await photoJson(page.request, withBack)).front.rotation;
	await page.getByRole('button', { name: m.user_menu }).click();
	await expect(page.getByRole('menu')).toBeVisible();
	for (const key of ['j', 'r', '1', 'b', 'c']) await page.keyboard.press(key);
	await expect(page).toHaveURL(own);
	await expect(page.getByTestId('front-state')).toHaveText(rotation(turn));
	await expect(page.getByTestId('front-handle-0')).toHaveCount(0);
	await page.keyboard.press('Escape'); // closes the menu, does not leave the photo
	await expect(page.getByRole('menu')).toHaveCount(0);
	await expect(page).toHaveURL(own);
});

test('a year-less date offer is picked with its number', async () => {
	await open(page, withBack);
	const date = field(page, m.photopage_field_date);
	const before = await date.inputValue();
	await date.fill('13.5.');
	const offer = page.getByTestId('date-hint').getByRole('button');
	await expect(offer).toHaveAttribute('aria-keyshortcuts', '1'); // no model suggestions on this photo
	await expect(offer.locator('kbd')).toHaveText('1');
	await date.press('Tab');
	await page.locator('body').press('1');
	await expect(date).toHaveValue('1974-05-13');
	await date.fill(before);
});

test('the help fits a phone and opens from its button', async () => {
	await page.setViewportSize({ width: 360, height: 740 });
	await open(page, withBack);
	await page.getByTestId('show-keys').click();
	const help = page.getByTestId('key-help');
	await expect(help).toBeVisible();
	const box = (await help.boundingBox())!;
	expect(box.x).toBeGreaterThanOrEqual(0);
	expect(box.x + box.width).toBeLessThanOrEqual(360);
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
	await page.keyboard.press('Escape');
	await expect(help).toHaveCount(0);
	await page.setViewportSize({ width: 1280, height: 800 });
});

test('"Taken" reads a time and a part of the day', async () => {
	await open(page, withBack);
	const german = m.photopage_field_date === 'Aufgenommen';
	const date = field(page, m.photopage_field_date); // "Taken" / "Aufgenommen"
	const hint = page.getByTestId('date-hint');
	const before = await date.inputValue();
	await expect(date).toHaveAttribute('placeholder', m.photopage_date_placeholder);
	await date.fill('14.6.1974 15:30');
	await expect(hint).toContainText('15:30');
	const part = german ? 'abends' : 'evening';
	await date.fill(`14.6.1974 ${part}`);
	await expect(hint).toContainText(`1974, ${part}`);
	await date.fill(german ? 'Juni 1974 abends' : 'June 1974 evening');
	await expect(hint).toContainText(m.error_part_of_day_needs_day);
	await expect(save(page)).toBeDisabled();
	await date.fill(before); // leave the field as it was
});

test('an unsure crop is confirmed with "OK as it is"', async () => {
	// the server only marks a crop unsure after an import; here the page is told so
	type Front = { id: string; crop: unknown; rotation: number; edit_version: number };
	let front!: Front;
	let version = 0;
	const photoUrl = new RegExp(`/api/v1/photos/${withBack}$`);
	const sideUrl = /\/api\/v1\/sides\/[0-9a-f-]+$/;
	await page.route(photoUrl, async (route) => {
		if (route.request().method() !== 'GET') return route.continue();
		const response = await route.fetch();
		const body = (await response.json()) as { version: number; front: Front };
		({ front, version } = body);
		await route.fulfill({
			response,
			json: { ...body, front: { ...body.front, crop_origin: 'unsure' } }
		});
	});
	let sent: unknown;
	await page.route(sideUrl, async (route) => {
		sent = route.request().postDataJSON();
		await route.fulfill({
			json: {
				id: front.id,
				kind: 'front',
				photo_id: withBack,
				rotation: front.rotation,
				crop: front.crop,
				crop_origin: 'manual',
				edit_version: front.edit_version,
				photo_version: version + 1
			}
		});
	});
	await open(page, withBack);
	const ok = (card: string) =>
		page.getByTestId(card).getByRole('button', { name: m.photopage_crop_ok });
	await expect(ok('back-card')).toHaveCount(0);
	await ok('front-card').click();
	await expect(ok('front-card')).toHaveCount(0);
	expect(sent).toMatchObject({ crop: front.crop, version });
	await page.unroute(photoUrl);
	await page.unroute(sideUrl);
});

test('a second browser gets the conflict dialog and nothing is lost', async ({
	browser
}, testInfo) => {
	const other = await signedIn(browser, testInfo, 'admin');
	await open(other, withBack);
	await open(page, withBack);

	await field(other, m.photopage_field_caption).fill('From B');
	await field(other, m.photopage_field_own_description).fill('B description');
	await save(other).click();
	await expect(saved(other)).toBeVisible();

	await field(page, m.photopage_field_caption).fill('From A');
	await field(page, m.photopage_field_back_text).fill('A back text');
	await save(page).click();
	const dialog = page.getByRole('dialog', { name: m.photopage_conflict_title });
	await expect(dialog).toBeVisible();
	const caption = dialog.getByTestId('conflict-caption');
	await expect(caption.getByTestId('conflict-mine')).toHaveText('From A');
	await expect(caption.getByTestId('conflict-theirs')).toHaveText('From B');
	// only real clashes are listed: nobody else touched the back text, nor did I the description
	await expect(dialog.getByTestId('conflict-back_text')).toHaveCount(0);
	await expect(dialog.getByTestId('conflict-own_description')).toHaveCount(0);

	await dialog.getByRole('button', { name: m.photopage_conflict_keep }).click();
	await expect(dialog).toHaveCount(0);
	await expect(saved(page)).toBeVisible();
	await expect(field(page, m.photopage_field_own_description)).toHaveValue('B description');
	const photo = await photoJson(page.request, withBack);
	expect(photo).toMatchObject({
		caption: 'From A',
		back_text: 'A back text',
		own_description: 'B description'
	});

	// without a clash there is no dialog, my change goes on top of theirs
	await open(other, withBack);
	await field(other, m.photopage_field_own_description).fill('B again');
	await save(other).click();
	await expect(saved(other)).toBeVisible();
	await field(page, m.photopage_field_back_names).fill('Oma\nOpa\nTante');
	await save(page).click();
	await expect(field(page, m.photopage_field_own_description)).toHaveValue('B again');
	await expect
		.poll(async () => (await photoJson(page.request, withBack)).back_names)
		.toBe('Oma\nOpa\nTante');
	await expect(dialog).toHaveCount(0);
	await expect(save(page)).toBeDisabled();
	expect((await photoJson(page.request, withBack)).own_description).toBe('B again');

	// the other way: theirs wins and my edit is dropped
	await open(other, withBack);
	await field(other, m.photopage_field_caption).fill('From B again');
	await save(other).click();
	await expect(saved(other)).toBeVisible();
	await field(page, m.photopage_field_caption).fill('From A again');
	await save(page).click();
	await expect(dialog).toBeVisible();
	await dialog.getByRole('button', { name: m.photopage_conflict_take }).click();
	await expect(dialog).toHaveCount(0);
	await expect(field(page, m.photopage_field_caption)).toHaveValue('From B again');
	await expect(save(page)).toBeDisabled();
	expect((await photoJson(page.request, withBack)).caption).toBe('From B again');
	await other.context().close();
});

test('undo restores a value, and a changed one cannot be undone', async () => {
	await open(page, withBack, '#history');
	const entries = page.getByTestId('history-entry');
	const caption = field(page, m.photopage_field_caption);
	await expect(caption).toHaveValue('From B again');

	// the newest entry is the caption of the other browser
	await entries.first().getByRole('button', { name: m.photopage_undo, exact: true }).click();
	await expect(caption).toHaveValue('From A');
	await expect(page.getByText(m.photopage_undone)).toBeVisible();
	expect((await photoJson(page.request, withBack)).caption).toBe('From A');

	// the first caption entry set a value that was replaced since
	await entries
		.filter({ hasText: m.photopage_field_caption })
		.last()
		.getByRole('button', { name: m.photopage_undo, exact: true })
		.click();
	await expect(page.getByText(m.error_changed_since)).toBeVisible();
	await expect(caption).toHaveValue('From A');

	// a bulk change from outside, undone from here as a batch
	const before = await photoJson(page.request, withBack);
	const bulk = await page.request.post('/api/v1/photos/bulk', {
		headers: HEADERS,
		data: { items: [{ photo_id: withBack, version: before.version }], set: { date_text: '1980' } }
	});
	expect(bulk.ok()).toBe(true);
	await page.reload();
	await expect(heading(page)).toBeVisible();
	await expect(field(page, m.photopage_field_date)).toHaveValue('1980');
	await entries.first().getByRole('button', { name: m.photopage_undo_batch }).click();
	await expect(field(page, m.photopage_field_date)).toHaveValue('1974-05-13');
	expect((await photoJson(page.request, withBack)).date_text).toBe('1974-05-13');
});

test('a viewer sees everything but cannot change it', async ({ browser }, testInfo) => {
	const viewer = await signedIn(browser, testInfo, 'photoviewer');
	await open(viewer, withBack);
	await expect(field(viewer, m.photopage_field_caption)).toHaveValue('From A');
	await expect(field(viewer, m.photopage_field_caption)).toHaveAttribute('readonly', '');
	await expect(field(viewer, m.photopage_field_date)).toHaveValue('1974-05-13');
	await expect(viewer.getByTestId('save')).toHaveCount(0);
	await expect(viewer.getByRole('heading', { name: m.photopage_history })).toHaveCount(0);
	await expect(viewer.getByRole('button', { name: m.photopage_trash })).toHaveCount(0);
	await expect(viewer.getByRole('button', { name: m.photopage_rotate_right })).toHaveCount(0);
	await expect(viewer.getByRole('button', { name: m.photopage_crop })).toHaveCount(0);
	await expect(viewer.getByRole('combobox', { name: m.photopage_field_tags })).toHaveCount(0);
	await expect(viewer.getByTestId('front-preview')).toBeVisible({ timeout: 30_000 });

	const download = viewer.getByTestId('download');
	await expect(download).toBeVisible();
	await expect
		.poll(async () => (await viewer.request.get(`/api/v1/photos/${withBack}/download`)).status(), {
			timeout: 20_000
		})
		.toBe(200);

	// the API says the same
	const patch = await viewer.request.patch(`/api/v1/photos/${withBack}`, {
		headers: HEADERS,
		data: { version: 1, caption: 'x' }
	});
	expect(patch.status()).toBe(403);
	await viewer.context().close();
});

test('previous and next follow the grid filters', async () => {
	await open(page, nav[1], `?album_id=${navAlbumId}`);
	const next = page.getByTestId('next');
	const previous = page.getByTestId('previous');
	await expect(next).toHaveAttribute('href', `/photos/${nav[2]}?album_id=${navAlbumId}`);
	await expect(previous).toHaveAttribute('href', `/photos/${nav[0]}?album_id=${navAlbumId}`);
	await next.click();
	await expect(page).toHaveURL(new RegExp(`/photos/${nav[2]}\\?album_id=${navAlbumId}$`));
	await expect(page.getByTestId('previous')).toHaveAttribute('href', /\/photos\//);
	await expect(page.getByTestId('next')).toHaveAttribute('aria-disabled', 'true');
});

test('leaving with unsaved changes asks first', async () => {
	const query = `?album_id=${navAlbumId}`;
	await open(page, nav[1], query);
	const next = page.getByTestId('next');
	const caption = field(page, m.photopage_field_caption);
	await expect(next).toHaveAttribute('href', `/photos/${nav[2]}${query}`);
	await caption.fill('unsaved');

	// cancel: the page and the text stay
	const asked: string[] = [];
	page.once('dialog', (dialog) => {
		asked.push(dialog.message());
		void dialog.dismiss();
	});
	await next.click();
	await expect.poll(() => asked).toEqual([m.photopage_leave]);
	await expect(page).toHaveURL(new RegExp(`/photos/${nav[1]}`));
	await expect(caption).toHaveValue('unsaved');

	// confirm: gone
	page.once('dialog', (dialog) => void dialog.accept());
	await next.click();
	await expect(page).toHaveURL(new RegExp(`/photos/${nav[2]}`));

	// an open crop with moved corners counts too, and Escape drops it
	await page.getByTestId('front-card').getByRole('button', { name: m.photopage_crop }).click();
	await page.getByTestId('front-handle-0').press('ArrowRight', { timeout: 20_000 });
	page.once('dialog', (dialog) => {
		asked.push(dialog.message());
		void dialog.dismiss();
	});
	await expect(page.getByTestId('previous')).toHaveAttribute('href', /\/photos\//);
	await page.getByTestId('previous').click();
	await expect.poll(() => asked).toHaveLength(2);
	await expect(page).toHaveURL(new RegExp(`/photos/${nav[2]}`));
	await expect(page.getByTestId('front-handle-0')).toBeVisible();
	await page.keyboard.press('Escape');
	await expect(page.getByTestId('front-handle-0')).toHaveCount(0);
	await expect(page.getByTestId('previous')).toHaveAttribute('href', /\/photos\//);
	await page.getByTestId('previous').click();
	await expect(page).toHaveURL(new RegExp(`/photos/${nav[1]}`));
	expect(asked).toHaveLength(2);
});

test('a photo is moved to the trash after a confirmation', async () => {
	const version = (await photoJson(page.request, nav[2])).version;
	const edited = await page.request.patch(`/api/v1/photos/${nav[2]}`, {
		headers: HEADERS,
		data: { version, caption: 'Before the trash' }
	});
	expect(edited.ok()).toBe(true);
	await open(page, nav[2], `?album_id=${navAlbumId}`);
	await page.getByRole('button', { name: m.photopage_trash, exact: true }).click();
	const dialog = page.getByRole('dialog', { name: m.photopage_trash_title });
	await dialog.getByRole('button', { name: m.check_cancel }).click();
	await expect(dialog).toHaveCount(0);
	expect(await photosOf(navAlbumId)).toHaveLength(3);

	await page.getByRole('button', { name: m.photopage_trash, exact: true }).click();
	await dialog.getByRole('button', { name: m.photopage_trash, exact: true }).click();
	await expect(page).toHaveURL(new RegExp(`/\\?album_id=${navAlbumId}$`));
	expect(await photosOf(navAlbumId)).toEqual(nav.slice(0, 2));

	// an editor can still open it, but nothing can be changed or undone
	await open(page, nav[2], '#history');
	await expect(page.getByText(m.photopage_in_trash)).toBeVisible();
	await expect(page.getByTestId('history-entry')).toHaveCount(1);
	await expect(page.getByRole('button', { name: m.photopage_undo })).toHaveCount(0);
	await expect(save(page)).toHaveCount(0);
});

test('the page works on a phone', async () => {
	await page.setViewportSize({ width: 360, height: 740 });
	await open(page, withBack);
	await expect(page.getByTestId('front-preview')).toBeVisible({ timeout: 30_000 });
	await expect(page.getByTestId('back-preview')).toBeVisible({ timeout: 30_000 });
	// the pictures decide how tall the cards are: a late one would push the back card out of view
	// after the key has scrolled to it
	for (const side of ['front', 'back']) {
		await expect
			.poll(async () => (await shown(page.getByTestId(`${side}-preview`))).width, {
				timeout: 30_000
			})
			.toBeGreaterThan(0);
	}
	await page.keyboard.press('b');
	await expect(page.getByTestId('back-card')).toBeFocused();
	await expect(page.getByTestId('back-card')).toBeInViewport();
	await page.keyboard.press('b');
	await expect(page.getByTestId('front-card')).toBeFocused();
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
	const root = page.getByTestId('photo-page');
	for (const button of await root.getByRole('button').all()) {
		if (!(await button.isVisible())) continue;
		expect((await button.boundingBox())?.height, await button.innerText()).toBeGreaterThanOrEqual(
			44
		);
	}
	await page.getByTestId('back-card').getByRole('button', { name: m.photopage_crop }).click();
	await expect(page.getByTestId('back-handle-0')).toBeVisible({ timeout: 20_000 });
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
	const handle = (await page.getByTestId('back-handle-0').boundingBox())!;
	expect(handle.width).toBeGreaterThanOrEqual(44);
	expect(handle.height).toBeGreaterThanOrEqual(44);
	// the album picker, its list and the chips fit and can be tapped
	await page
		.getByTestId('back-card')
		.getByRole('button', { name: m.photopage_crop_cancel })
		.click();
	const albums = page.getByRole('combobox', { name: m.photopage_field_albums, exact: true });
	await albums.focus();
	await expect(page.getByRole('option').first()).toBeVisible();
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
	for (const option of await page.getByRole('option').all()) {
		expect((await option.boundingBox())?.height).toBeGreaterThanOrEqual(44);
		expect(
			(await option.boundingBox())!.x + (await option.boundingBox())!.width
		).toBeLessThanOrEqual(360);
	}
	await page.keyboard.press('Escape');
	for (const chip of await page.getByTestId('album-chip').getByRole('button').all()) {
		const box = (await chip.boundingBox())!;
		expect(box.width).toBeGreaterThanOrEqual(44);
		expect(box.height).toBeGreaterThanOrEqual(44);
	}
	await page.getByTestId('back-card').getByRole('button', { name: m.photopage_crop }).click();
	await expect(page.getByTestId('back-handle-0')).toBeVisible({ timeout: 20_000 });
	// the loupe of a focused corner stays on the screen
	await page.getByTestId('back-handle-0').focus();
	const loupe = (await page.getByTestId('back-loupe').boundingBox())!;
	expect(loupe.x).toBeGreaterThanOrEqual(0);
	expect(loupe.x + loupe.width).toBeLessThanOrEqual(360);
	await page.setViewportSize({ width: 1280, height: 800 });
});

test('an album is found among 100 by typing and picked with the keyboard', async () => {
	const ids: string[] = [];
	for (let n = 1; n <= 100; n++) {
		const created = await page.request.post('/api/v1/albums', {
			headers: HEADERS,
			data: { name: `Search ${String(n).padStart(3, '0')}` }
		});
		ids.push(((await created.json()) as { id: string }).id);
	}
	const combobox = () =>
		page.getByRole('combobox', { name: m.photopage_field_albums, exact: true });
	const remove = page.getByRole('button', {
		name: m.albums_remove.replace('{name}', 'Search 042')
	});
	await open(page, withBack);
	await combobox().fill('search 042');
	await expect(page.getByRole('option')).toHaveCount(1);
	await page.keyboard.press('ArrowDown');
	await page.keyboard.press('Enter');
	await expect(page.getByTestId('album-chip').filter({ hasText: 'Search 042' })).toHaveCount(1);
	await expect(combobox()).toHaveValue('');
	await save(page).click();
	await expect(saved(page)).toBeVisible();

	// the next photo offers it first, under "Recently used"
	await open(page, nav[0]);
	await combobox().focus();
	await expect(page.getByRole('option').first()).toHaveText('Search 042');
	await expect(page.getByText(m.albums_recent, { exact: true })).toBeVisible();
	await page.keyboard.press('Escape');

	// a name that matches nothing says so
	await combobox().fill('zzz');
	await expect(page.getByText(m.albums_no_match)).toBeVisible();
	await combobox().fill('');

	// removing a chip with the keyboard: the focus goes to the next chip, or to the input
	await open(page, withBack);
	const chips = page.getByTestId('album-chip');
	await expect(chips).toHaveCount(2);
	await page.getByRole('button', { name: m.albums_remove.replace('{name}', ALBUM) }).press('Enter');
	await expect(remove).toBeFocused();
	await remove.press('Enter');
	await expect(remove).toHaveCount(0);
	await expect(combobox()).toBeFocused();
	// the album of the photo comes back, only the other one is dropped
	await combobox().fill(ALBUM);
	await page.getByRole('option', { name: ALBUM, exact: true }).click();
	await expect(chips).toHaveCount(1);
	await save(page).click();
	await expect(saved(page)).toBeVisible();
	for (const id of ids) await page.request.delete(`/api/v1/albums/${id}`, { headers: HEADERS });
});

test('the editor shows what gets exported', async () => {
	await open(page, withBack, '#quality');
	const panel = page.getByTestId('export-preview');
	const tab = (name: string) =>
		page.getByRole('tablist', { name: m.photopage_tabs }).getByRole('tab', { name });
	await expect(panel.getByRole('heading', { name: m.export_preview_title })).toBeVisible();
	await expect(panel).toContainText('DateTimeOriginal');
	await expect(panel.getByText(m.export_preview_no_targets)).toBeVisible();

	// a saved caption with markup is shown as text, after the save
	const caption = field(page, m.photopage_field_caption);
	await tab(m.photopage_fields).click();
	const before = await caption.inputValue();
	await caption.fill('<b>Beach</b>');
	await save(page).click();
	await expect(saved(page)).toBeVisible();
	await tab(m.photopage_tab_quality).click();
	await expect(panel).toContainText('<b>Beach</b>');
	await expect(panel.locator('b')).toHaveCount(0);
	await tab(m.photopage_fields).click();
	await caption.fill(before);
	await save(page).click();
	await expect
		.poll(async () => (await photoJson(page.request, withBack)).caption ?? '')
		.toBe(before);
	await tab(m.photopage_tab_quality).click();
	await expect(panel).not.toContainText('<b>Beach</b>');

	// with a target, the file name and the note about numbers show
	const created = await page.request.post('/api/v1/targets', {
		headers: HEADERS,
		data: { name: 'Preview folder', type: 'folder', settings: { subfolder: 'preview' } }
	});
	expect(created.status()).toBe(201);
	const target = ((await created.json()) as { id: string }).id;
	await page.reload();
	await expect(panel.getByText(m.export_preview_number_note)).toBeVisible();
	await expect(panel).toContainText('Preview folder');
	await expect(panel).toContainText(/\.jpg/);
	await page.request.delete(`/api/v1/targets/${target}`, { headers: HEADERS });

	// the open panel does not widen a phone
	await page.setViewportSize({ width: 360, height: 740 });
	await page.reload();
	await expect(panel).toContainText('DateTimeOriginal');
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
	await page.setViewportSize({ width: 1280, height: 800 });
});

test('a viewer has no export panel', async ({ browser }, testInfo) => {
	const viewer = await signedIn(browser, testInfo, 'photoviewer');
	await open(viewer, withBack);
	await expect(viewer.getByTestId('photo-page')).toBeVisible();
	await expect(viewer.getByTestId('export-preview')).toHaveCount(0);
	await viewer.context().close();
});
