import {
	expect,
	test,
	type BrowserContext,
	type Locator,
	type Page,
	type TestInfo
} from '@playwright/test';
import {
	HEADERS,
	PHONE,
	adminContext,
	expectAccessible,
	messagesOf,
	type Messages
} from './library';

// Runs last, on the library the other specs leave: albums, sessions, exports, duplicates and
// suggestions all exist, so every route shows real content.
const DESKTOP = { width: 1280, height: 800 };

let admin: BrowserContext;
let m: Messages;
let ids: Record<string, string>;

const first = async (path: string) => {
	const response = await admin.request.get(`/api/v1/${path}`);
	const body = (await response.json()) as { id: string }[] | { items: { id: string }[] };
	const list = Array.isArray(body) ? body : body.items;
	expect(list.length, path).toBeGreaterThan(0);
	return list[0].id;
};

test.beforeAll(async ({ browser }, testInfo) => {
	m = messagesOf(testInfo);
	admin = await adminContext(browser, testInfo);
	ids = {
		albumId: await first('albums'),
		photoId: await first('photos?limit=1'),
		sessionId: await first('sessions'),
		exportId: await first('exports')
	};
});

test.afterAll(async () => {
	await admin.close();
});

async function open(page: Page, path: string) {
	await page.goto(path);
	await page.waitForLoadState('networkidle');
	await expect(page.locator('h1').first()).toBeVisible();
}

const ROUTES = [
	'/',
	'/albums',
	'/albums/{albumId}',
	'/tags',
	'/places',
	'/photos/{photoId}',
	'/review',
	'/import',
	'/import/upload',
	'/import/check',
	'/import/sessions/{sessionId}',
	'/duplicates',
	'/exports',
	'/exports/{exportId}',
	'/trash',
	'/settings',
	'/admin/users',
	'/admin/targets',
	'/admin/export',
	'/admin/ai',
	'/admin/map',
	'/admin/signin',
	'/about'
];

async function check(testInfo: TestInfo, route: string) {
	const path = route.replace(/\{(\w+)\}/g, (_, key: string) => ids[key]);
	const page = await admin.newPage();
	await page.setViewportSize(DESKTOP);
	await open(page, path);
	await expectAccessible(page, testInfo, `${path} desktop`);

	await page.emulateMedia({ colorScheme: 'dark' });
	await open(page, path);
	// the theme "System" follows the browser: without the class the pass would test the light theme
	await expect(page.locator('html'), `${path} is not in the dark theme`).toHaveClass(/\bdark\b/);
	await expectAccessible(page, testInfo, `${path} dark`);

	await page.emulateMedia({ colorScheme: 'light' });
	await page.setViewportSize(PHONE);
	await open(page, path);
	await expectAccessible(page, testInfo, `${path} phone`);
	const width = await page.evaluate(() => document.documentElement.scrollWidth);
	expect(width, `${path} scrolls sideways at ${PHONE.width} px`).toBeLessThanOrEqual(PHONE.width);
	await page.close();
}

for (const name of ROUTES) {
	// eslint-disable-next-line no-empty-pattern -- Playwright wants a destructured first argument
	test(`${name} is accessible on desktop, dark and phone`, async ({}, testInfo) => {
		test.setTimeout(120_000);
		await check(testInfo, name);
	});
}

// eslint-disable-next-line no-empty-pattern -- Playwright wants a destructured first argument
test('the error page of an unknown address is accessible', async ({}, testInfo) => {
	for (const scheme of ['light', 'dark'] as const) {
		const page = await admin.newPage();
		await page.setViewportSize(DESKTOP);
		await page.emulateMedia({ colorScheme: scheme });
		await page.goto('/this-page-does-not-exist'); // the app shell answers, its router shows the error page
		await expect(page.getByRole('heading', { name: '404' })).toBeVisible();
		await expectAccessible(page, testInfo, `error page ${scheme}`);
		await page.close();
	}
});

// the selected tab has a line under it that the others lack, inside its tab list
// eslint-disable-next-line no-empty-pattern -- Playwright wants a destructured first argument
test('the selected tab is marked apart from the others', async ({}) => {
	for (const path of [`/photos/${ids.photoId}`, '/admin/users']) {
		const page = await admin.newPage();
		await page.setViewportSize(DESKTOP);
		await open(page, path);
		const list = page.getByRole('tablist').first();
		const line = (tab: Locator) =>
			tab.evaluate((el) => {
				const after = getComputedStyle(el, '::after');
				return Number(after.opacity) > 0 ? parseFloat(after.height) : 0;
			});
		const selected = list.getByRole('tab', { selected: true });
		await expect(selected, path).toHaveCount(1);
		expect(await line(selected), `${path} selected`).toBeGreaterThan(0);
		for (const tab of await list.getByRole('tab', { selected: false }).all())
			expect(await line(tab), `${path} other`).toBe(0);
		expect(await list.evaluate((el) => el.scrollHeight <= el.clientHeight), `${path} clipped`).toBe(
			true
		);
		await page.close();
	}
});

// eslint-disable-next-line no-empty-pattern -- Playwright wants a destructured first argument
test('the keyboard help is accessible', async ({}, testInfo) => {
	const page = await admin.newPage();
	await page.setViewportSize(DESKTOP);
	await open(page, `/photos/${ids.photoId}`);
	await page.keyboard.press('?');
	await expect(page.getByTestId('key-help')).toBeVisible();
	await expectAccessible(page, testInfo, 'keyboard help');
	await page.close();
});

// eslint-disable-next-line no-empty-pattern -- Playwright wants a destructured first argument
test('the user menu is accessible', async ({}, testInfo) => {
	const page = await admin.newPage();
	await page.setViewportSize(DESKTOP);
	await open(page, '/');
	await page.getByRole('button', { name: m.user_menu }).click();
	await expect(page.getByRole('menuitem', { name: m.logout })).toBeVisible();
	await expectAccessible(page, testInfo, 'user menu');
	await page.close();
});

// eslint-disable-next-line no-empty-pattern -- Playwright wants a destructured first argument
test('the More menu of the phone bar is accessible', async ({}, testInfo) => {
	const page = await admin.newPage();
	await page.setViewportSize(PHONE);
	await open(page, '/');
	await page
		.getByRole('navigation', { name: m.nav_main })
		.getByRole('button', { name: new RegExp('^' + m.nav_more) })
		.click();
	await expect(page.getByRole('menuitem', { name: m.nav_trash })).toBeVisible();
	await expectAccessible(page, testInfo, 'more menu');
	await page.close();
});

// eslint-disable-next-line no-empty-pattern -- Playwright wants a destructured first argument
test('the dialogs of the places page are accessible', async ({}, testInfo) => {
	const created = await admin.request.post('/api/v1/custom-places', {
		headers: HEADERS,
		data: { name: 'Axe place', aliases: ['Axe'], latitude: 50, longitude: 8 }
	});
	expect(created.status()).toBe(201);
	const { id } = (await created.json()) as { id: string };
	try {
		for (const viewport of [DESKTOP, PHONE]) {
			const page = await admin.newPage();
			await page.setViewportSize(viewport);
			await open(page, '/places');
			await expectAccessible(page, testInfo, `places table ${viewport.width}`);
			await page.getByRole('button', { name: m.places_new, exact: true }).click();
			await expect(page.getByRole('dialog')).toBeVisible();
			await expectAccessible(page, testInfo, `new place ${viewport.width}`);
			await page.keyboard.press('Escape');
			await page
				.getByRole('row', { name: /Axe place/ })
				.getByRole('button', { name: new RegExp(m.places_edit) })
				.click();
			await expect(page.getByRole('dialog')).toBeVisible();
			await expectAccessible(page, testInfo, `edit place ${viewport.width}`);
			await page.close();
		}
	} finally {
		await admin.request.delete(`/api/v1/custom-places/${id}`, { headers: HEADERS });
	}
});

// eslint-disable-next-line no-empty-pattern -- Playwright wants a destructured first argument
test('the map picker dialog is accessible without the map', async ({}, testInfo) => {
	for (const viewport of [DESKTOP, PHONE]) {
		const page = await admin.newPage();
		await page.setViewportSize(viewport);
		// the map code never loads: the picker shows its search and coordinate fields
		let hits = 0;
		await page.route('**/*maplibre*', (route) => {
			hits++;
			return route.abort();
		});
		await open(page, `/photos/${ids.photoId}`);
		await page.getByRole('button', { name: m.map_pick, exact: true }).click();
		await expect(
			page.getByRole('status').getByText(m.map_unavailable, { exact: true })
		).toBeVisible();
		expect(hits).toBeGreaterThan(0);
		await expectAccessible(page, testInfo, `map picker ${viewport.width}`);
		await page.close();
	}
});
