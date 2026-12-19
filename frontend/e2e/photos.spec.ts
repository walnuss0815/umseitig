import { execFileSync } from 'node:child_process';
import { copyFileSync, mkdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import {
	expect,
	test,
	type APIRequestContext,
	type Browser,
	type BrowserContext,
	type Page,
	type TestInfo
} from '@playwright/test';
import { serverDir } from './paths';

type Messages = Record<string, string>;
type Item = { id: string; version: number };

const load = (locale: string) =>
	JSON.parse(readFileSync(`messages/${locale}.json`, 'utf8')) as Messages;
const messages = { en: load('en'), de: load('de') };

const PASSWORD = 'correct-horse-battery';
const PHONE = { width: 360, height: 740 };
const SEEDED = 2000;
const PAGE = 120;
const HEADERS = { 'X-Umseitig': '1' };

// The tests change the seeded data one after the other: serial, and no retries (see the config).
test.describe.configure({ mode: 'serial' });

let m: Messages;
let editor: BrowserContext;
let viewer: BrowserContext;
let admin: BrowserContext;
let dataDir: string;

const tiles = (p: Page) => p.getByTestId('photo-tile');
const boxes = (p: Page) => p.getByTestId('photo-tile').getByRole('checkbox');
const bar = (p: Page) => p.getByRole('region', { name: m.select_bar });

// Every photo the API lists for a filter, page by page.
async function listAll(request: APIRequestContext, filter = ''): Promise<Item[]> {
	const items: Item[] = [];
	let cursor = '';
	do {
		const response = await request.get(`/api/v1/photos?limit=500${filter}${cursor}`);
		const page = (await response.json()) as { items: Item[]; next_cursor: string | null };
		items.push(...page.items);
		cursor = page.next_cursor ? `&cursor=${encodeURIComponent(page.next_cursor)}` : '';
	} while (cursor);
	return items;
}

async function pick(p: Page, label: string, option: string) {
	await p.getByLabel(label, { exact: true }).click();
	await p.getByRole('option', { name: option, exact: true }).click();
}

// Clicks the first checkbox, then shift-clicks the n-th: the range is selected.
async function selectRange(p: Page, count: number) {
	await boxes(p).first().click();
	await boxes(p)
		.nth(count - 1)
		.click({ modifiers: ['Shift'] });
	await expect(bar(p).getByText(m.select_count.replace('{count}', String(count)))).toBeVisible();
}

async function bulkRequest(p: Page, act: () => Promise<void>) {
	const requests: { items: Item[]; set: Record<string, unknown> }[] = [];
	p.on('request', (request) => {
		if (request.url().endsWith('/api/v1/photos/bulk')) {
			requests.push(request.postDataJSON() as (typeof requests)[number]);
		}
	});
	await act();
	return requests;
}

async function newContext(browser: Browser, testInfo: TestInfo, username: string, role: string) {
	const { baseURL, locale } = testInfo.project.use;
	const context = await browser.newContext({ baseURL, locale, viewport: PHONE });
	const created = await admin.request.post('/api/v1/users', {
		headers: HEADERS,
		data: {
			username,
			display_name: username,
			role,
			language: testInfo.project.name,
			password: PASSWORD
		}
	});
	expect([201, 409]).toContain(created.status()); // 409: left from an earlier run
	const login = await context.request.post('/api/v1/auth/login', {
		headers: HEADERS,
		data: { username, password: PASSWORD }
	});
	expect(login.ok()).toBe(true);
	return context;
}

test.beforeAll(async ({ browser }, testInfo) => {
	const { baseURL, locale } = testInfo.project.use;
	m = messages[testInfo.project.name === 'de' ? 'de' : 'en'];
	admin = await browser.newContext({ baseURL, locale });
	// The auth spec normally runs first; set up the admin only when nobody did yet.
	const setup = await admin.request.get('/api/v1/setup');
	if (((await setup.json()) as { needed: boolean }).needed) {
		const created = await admin.request.post('/api/v1/setup', {
			headers: HEADERS,
			data: {
				username: 'admin',
				display_name: 'Admin',
				language: testInfo.project.name,
				password: PASSWORD
			}
		});
		expect(created.status()).toBe(201);
	}
	const login = await admin.request.post('/api/v1/auth/login', {
		headers: HEADERS,
		data: { username: 'admin', password: PASSWORD }
	});
	expect(login.ok()).toBe(true);

	dataDir = join(serverDir(new URL(baseURL ?? '').port), 'data');
	execFileSync(
		'uv',
		[
			'run',
			'--locked',
			'--project',
			'../backend',
			'python',
			'../backend/scripts/seed_photos.py',
			dataDir,
			String(SEEDED)
		],
		{ stdio: 'inherit' }
	);

	editor = await newContext(browser, testInfo, 'grideditor', 'editor');
	viewer = await newContext(browser, testInfo, 'gridviewer', 'viewer');
});

test.afterAll(async () => {
	await Promise.all([admin, editor, viewer].map((context) => context.close()));
});

test('the first screen is there within two seconds on a phone', async () => {
	const page = await editor.newPage();
	const start = Date.now();
	await page.goto('/');
	const first = tiles(page).first().getByRole('img');
	await expect(first).toBeVisible();
	await expect
		.poll(() => first.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0))
		.toBe(true);
	expect(Date.now() - start).toBeLessThan(2000);

	await expect(tiles(page)).toHaveCount(PAGE);
	// the placeholder height of tiles that are not rendered yet (content-visibility) is about right
	const height = await tiles(page)
		.first()
		.evaluate((el) => el.getBoundingClientRect().height);
	expect(Math.abs(height - 11.25 * 16)).toBeLessThan(8);
	expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
		true
	);
	// every tile links to the photo page, every image has an alternative text
	await expect(tiles(page).first().getByRole('link')).toHaveAttribute(
		'href',
		/^\/photos\/[0-9a-f-]+$/
	);
	for (const alt of await page
		.locator('[data-testid=photo-tile] img')
		.evaluateAll((imgs) => imgs.map((img) => img.getAttribute('alt')))) {
		expect(alt).toBeTruthy();
	}
	await page.close();
});

test('scrolling loads the next pages without the layout jumping', async () => {
	const page = await editor.newPage();
	await page.addInitScript(() => {
		const shifts = { value: 0 };
		(window as unknown as { shifts: typeof shifts }).shifts = shifts;
		new PerformanceObserver((list) => {
			for (const entry of list.getEntries() as unknown as {
				value: number;
				hadRecentInput: boolean;
			}[]) {
				if (!entry.hadRecentInput) shifts.value += entry.value;
			}
		}).observe({ type: 'layout-shift', buffered: true });
	});
	await page.goto('/');
	await expect(tiles(page)).toHaveCount(PAGE);
	const more = page.waitForResponse((response) => response.url().includes('cursor='));
	await expect
		.poll(async () => {
			await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
			return tiles(page).count();
		})
		.toBeGreaterThan(PAGE);
	expect((await more).ok()).toBe(true);
	for (let step = 0; step < 6; step++) {
		await page.evaluate(() => window.scrollBy(0, window.innerHeight * 2));
		await page.waitForTimeout(150);
	}
	// cumulative layout shift of the whole visit
	const shift = await page.evaluate(
		() => (window as unknown as { shifts: { value: number } }).shifts.value
	);
	expect(shift).toBeLessThan(0.1);
	await page.close();
});

test('filters narrow the grid and live in the URL', async () => {
	const page = await editor.newPage();
	await page.goto('/');
	await expect(tiles(page)).toHaveCount(PAGE);

	await pick(page, m.filter_tag, 'Seed tag');
	await expect(page).toHaveURL(/[?&]tag_id=[0-9a-f-]+/);
	await expect(tiles(page)).toHaveCount(20);
	// a tile hands the filter on to the photo page
	await expect(tiles(page).first().getByRole('link')).toHaveAttribute('href', /\?tag_id=/);
	await page.reload();
	await expect(tiles(page)).toHaveCount(20);

	await page.getByRole('button', { name: m.filter_reset }).click();
	await expect(page).toHaveURL(/\/$/);
	await expect(tiles(page)).toHaveCount(PAGE);

	await pick(page, m.filter_album, 'Seed album');
	await expect(page).toHaveURL(/[?&]album_id=/);
	await expect(tiles(page)).toHaveCount(PAGE);
	await page.getByRole('button', { name: m.filter_reset }).click();

	await page.getByLabel(m.filter_crop_check).check();
	await expect(page).toHaveURL(/crop_check=1/);
	await expect(tiles(page)).toHaveCount(40);
	await page.getByLabel(m.filter_crop_check).uncheck();

	await page.getByLabel(m.filter_undated).check();
	await expect(page).toHaveURL(/undated=1/);
	await expect(tiles(page)).toHaveCount(PAGE);
	await expect(page.getByRole('img', { name: m.grid_alt_undated })).toHaveCount(PAGE);
	await page.close();
});

test('an editor sets the date of 30 photos in one step', async () => {
	const page = await editor.newPage();
	const before = (await listAll(editor.request, '&undated=true')).length;
	await page.goto('/?undated=1');
	await expect(tiles(page)).toHaveCount(PAGE);

	await selectRange(page, 30);
	const requests = await bulkRequest(page, async () => {
		await bar(page).getByRole('button', { name: m.bulk_date }).click();
		const dialog = page.getByRole('dialog');
		await dialog.getByLabel(m.bulk_date_label, { exact: true }).fill('summer 74');
		// the server's reading of the text is shown while typing
		await expect(dialog.getByRole('status')).toContainText(/1974/);
		await dialog.getByRole('button', { name: m.bulk_apply }).click();
		await expect(dialog).toBeHidden();
		await expect(bar(page)).toBeHidden();
	});
	expect(requests).toHaveLength(1);
	expect(requests[0].items).toHaveLength(30);
	expect(requests[0].set).toEqual({ date_text: 'summer 74' });
	// focus goes to the page heading, not to a button that is gone
	await expect(page.getByRole('heading', { name: m.photos_title })).toBeFocused();

	// the 30 left the "undated" grid, the rest moved up
	await expect(tiles(page)).toHaveCount(PAGE);
	expect((await listAll(editor.request, '&undated=true')).length).toBe(before - 30);
	await page.close();
});

test('a date that makes no sense is shown, not saved', async () => {
	const page = await editor.newPage();
	await page.goto('/?undated=1');
	await expect(tiles(page)).toHaveCount(PAGE);
	await boxes(page).first().click();
	await bar(page).getByRole('button', { name: m.bulk_date }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByLabel(m.bulk_date_label, { exact: true }).fill('31.2.1980');
	await expect(dialog.getByRole('status')).toHaveText(m.error_invalid_date);
	await expect(dialog.getByRole('button', { name: m.bulk_apply })).toBeDisabled();
	await page.close();
});

test('an editor adds a new tag to photos from the menu', async () => {
	const page = await editor.newPage();
	await page.goto('/');
	await expect(tiles(page)).toHaveCount(PAGE);
	await selectRange(page, 3);
	await bar(page).getByRole('button', { name: m.bulk_tags }).click();
	await page.getByRole('menuitem', { name: m.bulk_tags_add }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByLabel(m.tag_name, { exact: true }).fill('Fresh tag');
	await dialog.getByLabel(m.tag_name, { exact: true }).press('Enter');
	await expect(
		dialog.getByRole('button', { name: m.tag_drop.replace('{name}', 'Fresh tag') })
	).toBeVisible();
	await dialog.getByRole('button', { name: m.bulk_apply }).click();
	await expect(dialog).toBeHidden();

	// the filter bar knows the new tag
	await pick(page, m.filter_tag, 'Fresh tag');
	await expect(tiles(page)).toHaveCount(3);
	await page.close();
});

test('a photo changed elsewhere stops the bulk edit and names the conflict', async () => {
	const page = await editor.newPage();
	await page.goto('/');
	await expect(tiles(page)).toHaveCount(PAGE);
	await boxes(page).first().click();

	const href = await tiles(page).first().getByRole('link').getAttribute('href');
	const id = (href ?? '').split('/').pop()?.split('?')[0];
	const current = (await (await admin.request.get(`/api/v1/photos/${id}`)).json()) as Item;
	const changed = await admin.request.patch(`/api/v1/photos/${id}`, {
		headers: HEADERS,
		data: { version: current.version, caption: 'changed elsewhere' }
	});
	expect(changed.ok()).toBe(true);

	await bar(page).getByRole('button', { name: m.bulk_date }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByLabel(m.bulk_date_label, { exact: true }).fill('1980');
	await expect(dialog.getByRole('status')).toContainText(/1980/);
	await dialog.getByRole('button', { name: m.bulk_apply }).click();
	const conflict = page.getByRole('dialog', { name: m.conflict_title });
	await expect(conflict).toBeVisible();
	await conflict.getByRole('button', { name: m.conflict_reload }).click();
	await expect(conflict).toBeHidden();

	// the selection took over the current version: the same edit goes through now
	await expect(bar(page)).toBeVisible();
	await bar(page).getByRole('button', { name: m.bulk_date }).click();
	await page.getByRole('dialog').getByLabel(m.bulk_date_label, { exact: true }).fill('1980');
	await expect(page.getByRole('dialog').getByRole('status')).toContainText(/1980/);
	await page.getByRole('dialog').getByRole('button', { name: m.bulk_apply }).click();
	await expect(bar(page)).toBeHidden();
	await page.close();
});

test('a date without a year can be applied and says how it is read', async () => {
	const page = await editor.newPage();
	await page.goto('/');
	await expect(tiles(page)).toHaveCount(PAGE);
	await boxes(page).first().click();
	await bar(page).getByRole('button', { name: m.bulk_date }).click();
	const dialog = page.getByRole('dialog');
	await dialog.getByLabel(m.bulk_date_label, { exact: true }).fill('13.5.');
	await expect(dialog.getByRole('status')).toHaveText(m.bulk_date_no_year);
	await expect(dialog.getByRole('button', { name: m.bulk_apply })).toBeEnabled();
	await page.close();
});

const tileIds = (page: Page, count: number) =>
	tiles(page)
		.getByRole('link')
		.evaluateAll((links) =>
			links.map((link) => (link.getAttribute('href') ?? '').split('/').pop()!.split('?')[0])
		)
		.then((ids) => ids.slice(0, count));

test('an editor clears the place and the date of photos', async () => {
	const page = await editor.newPage();
	await page.goto('/');
	await expect(tiles(page)).toHaveCount(PAGE);
	const ids = await tileIds(page, 2);
	const read = async () =>
		Promise.all(
			ids.map(
				async (id) =>
					(await (await admin.request.get(`/api/v1/photos/${id}`)).json()) as {
						place_name: string | null;
						date_value: string | null;
					}
			)
		);

	await selectRange(page, 2);
	await bar(page).getByRole('button', { name: m.bulk_place }).click();
	let dialog = page.getByRole('dialog');
	await dialog.getByLabel(m.bulk_place_name, { exact: true }).fill('Berlin');
	await dialog.getByRole('button', { name: m.bulk_apply }).click();
	await expect(bar(page)).toBeHidden();
	expect((await read()).map((photo) => photo.place_name)).toEqual(['Berlin', 'Berlin']);

	await selectRange(page, 2);
	await bar(page).getByRole('button', { name: m.bulk_place }).click();
	dialog = page.getByRole('dialog');
	await dialog.getByRole('button', { name: m.bulk_place_clear }).click();
	await expect(bar(page)).toBeHidden();
	expect((await read()).map((photo) => photo.place_name)).toEqual([null, null]);

	expect((await read()).every((photo) => photo.date_value)).toBe(true);
	await selectRange(page, 2);
	await bar(page).getByRole('button', { name: m.bulk_date }).click();
	await page.getByRole('dialog').getByRole('button', { name: m.bulk_date_clear }).click();
	await expect(bar(page)).toBeHidden();
	expect((await read()).map((photo) => photo.date_value)).toEqual([null, null]);
	await page.close();
});

test('a rotated tile loads its new preview as soon as it exists', async () => {
	const page = await editor.newPage();
	await page.goto('/');
	await expect(tiles(page)).toHaveCount(PAGE);
	const image = tiles(page).nth(5).locator('img');
	const [, side, version] = /sides\/([0-9a-f-]+)\/preview\/400\?v=(\d+)$/.exec(
		(await image.getAttribute('src')) ?? ''
	)!;
	await tiles(page).nth(5).getByRole('checkbox').click();
	await bar(page).getByRole('button', { name: m.bulk_rotate }).click();
	await page.getByRole('menuitem', { name: m.bulk_rotate_90 }).click();
	// the render is queued; the seeded photos have no original, so there is no real one: the
	// server serves the old picture for the new version until this file appears
	const next = Number(version) + 1;
	await expect(image).toHaveAttribute('src', new RegExp(`v=${next}$`));
	const hex = side.replaceAll('-', '');
	const file = (v: number) =>
		join(dataDir, 'previews', hex.slice(0, 2), hex.slice(2, 4), `${side}-${v}-400.webp`);
	mkdirSync(dirname(file(next)), { recursive: true });
	copyFileSync(file(Number(version)), file(next));
	await expect(image).toHaveAttribute('src', new RegExp(`v=${next}&r=1$`), { timeout: 10_000 });
	await page.close();
});

test('coming back to the grid keeps the photos and the scroll position', async () => {
	const page = await editor.newPage();
	await page.goto('/');
	await expect(tiles(page)).toHaveCount(PAGE);
	await expect
		.poll(async () => {
			await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
			return tiles(page).count();
		})
		.toBeGreaterThan(PAGE);
	await page.evaluate(() => window.scrollBy(0, -1500));
	const loaded = await tiles(page).count();
	const top = await page.evaluate(() => window.scrollY);
	expect(top).toBeGreaterThan(1500);

	await page
		.getByRole('navigation', { name: m.nav_main })
		.getByRole('link', { name: m.nav_settings })
		.click();
	await expect(page).toHaveURL(/\/settings/);
	await page.goBack();
	// the grid is back as it was (the end of the page may load further photos meanwhile)
	await expect.poll(() => tiles(page).count()).toBeGreaterThanOrEqual(loaded);
	await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(top - 300);
	await page.close();
});

test('an editor moves 30 photos to the trash in one step', async () => {
	const page = await editor.newPage();
	const before = (await listAll(editor.request)).length;
	await page.goto('/');
	await expect(tiles(page)).toHaveCount(PAGE);

	await selectRange(page, 30);
	const requests = await bulkRequest(page, async () => {
		await bar(page).getByRole('button', { name: m.bulk_trash }).click();
		const dialog = page.getByRole('dialog');
		await expect(dialog).toContainText('30');
		await dialog.getByRole('button', { name: m.bulk_trash }).click();
		await expect(bar(page)).toBeHidden();
	});
	expect(requests).toHaveLength(1);
	expect(requests[0].items).toHaveLength(30);
	expect(requests[0].set).toEqual({ trash: true });

	await expect(tiles(page)).toHaveCount(PAGE);
	expect((await listAll(editor.request)).length).toBe(before - 30);
	await page.close();
});

test('select all, and x on a focused tile', async () => {
	const page = await editor.newPage();
	await page.goto('/');
	await expect(tiles(page)).toHaveCount(PAGE);
	await page
		.getByLabel(m.select_all_loaded.replace('{count}', String(PAGE)), { exact: true })
		.check();
	await expect(bar(page).getByText(m.select_count.replace('{count}', String(PAGE)))).toBeVisible();
	await bar(page).getByRole('button', { name: m.select_clear }).click();
	await expect(bar(page)).toBeHidden();

	// a checkbox says which photo it belongs to
	const name = new RegExp(
		`^${m.select_photo.replace('{position}', '2').replace('{label}', '.+')}$`
	);
	await expect(tiles(page).nth(1).getByRole('checkbox', { name })).toBeVisible();

	await tiles(page).nth(2).getByRole('link').focus();
	await page.keyboard.press('x');
	await expect(bar(page).getByText(m.select_count.replace('{count}', '1'))).toBeVisible();
	await page.close();
});

test('a viewer browses without selecting or editing', async () => {
	const page = await viewer.newPage();
	await page.goto('/');
	await expect(tiles(page)).toHaveCount(PAGE);
	await expect(page.getByRole('checkbox', { name: m.filter_undated })).toBeVisible();
	await expect(boxes(page)).toHaveCount(0);
	await expect(page.getByLabel(m.select_all_loaded.replace('{count}', String(PAGE)))).toHaveCount(
		0
	);
	await tiles(page).first().getByRole('link').focus();
	await page.keyboard.press('x');
	await expect(bar(page)).toHaveCount(0);
	// navigation: albums yes, import and trash no
	const nav = page.getByRole('navigation', { name: m.nav_main });
	await expect(nav.getByRole('link', { name: m.nav_albums })).toBeVisible();
	await expect(nav.getByRole('link', { name: m.nav_trash })).toHaveCount(0);
	await expect(nav.getByRole('link', { name: m.nav_import })).toHaveCount(0);
	await page.close();
});

test('an editor sees Albums, Import and Trash in the navigation', async () => {
	const page = await editor.newPage();
	await page.goto('/');
	const nav = page.getByRole('navigation', { name: m.nav_main });
	for (const name of [m.nav_photos, m.nav_albums, m.nav_import, m.nav_trash, m.nav_settings]) {
		await expect(nav.getByRole('link', { name })).toBeVisible();
	}
	// at 360 px no label sticks out of its link or out of the screen
	for (const link of await nav.getByRole('link').all()) {
		const box = await link.boundingBox();
		expect(box!.x + box!.width).toBeLessThanOrEqual(PHONE.width);
		expect(await link.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
	}
	await page.close();
});
