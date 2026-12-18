import { readFileSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';

type Messages = Record<string, string>;

const load = (locale: string) =>
	JSON.parse(readFileSync(`messages/${locale}.json`, 'utf8')) as Messages;
const messages = { en: load('en'), de: load('de') };

const PASSWORD = 'correct-horse-battery';
const ALBUM = 'Summer 1987';

test.describe.configure({ mode: 'serial' });

let page: Page;
let m: Messages;

async function pick(p: Page, label: string, option: string) {
	await p.getByLabel(label, { exact: true }).click();
	await p.getByRole('option', { name: option, exact: true }).click();
}

test.beforeAll(async ({ browser }, testInfo) => {
	const { baseURL, locale } = testInfo.project.use;
	m = messages[testInfo.project.name === 'de' ? 'de' : 'en'];
	const context = await browser.newContext({ baseURL, locale });
	// The auth spec normally runs first; set up the admin only when nobody did yet.
	const setup = await context.request.get('/api/v1/setup');
	if (((await setup.json()) as { needed: boolean }).needed) {
		const created = await context.request.post('/api/v1/setup', {
			headers: { 'X-Umseitig': '1' },
			data: {
				username: 'admin',
				display_name: 'Admin',
				language: testInfo.project.name,
				password: PASSWORD
			}
		});
		expect(created.status()).toBe(201);
	}
	page = await context.newPage();
	await page.goto('/');
	const username = page.getByLabel(m.field_username, { exact: true });
	await expect(username.or(page.getByText(m.photos_empty))).toBeVisible();
	if (await username.isVisible()) {
		await username.fill('admin');
		await page.getByLabel(m.field_password, { exact: true }).fill(PASSWORD);
		await page.getByRole('button', { name: m.login_submit }).click();
	}
	await expect(page.getByText(m.photos_empty)).toBeVisible();
});

test.afterAll(async () => {
	await page.context().close();
});

test('start listening into a new album', async () => {
	await page.getByRole('link', { name: m.nav_import }).first().click();
	await expect(page).toHaveURL(/\/import$/);
	await expect(page.getByRole('heading', { name: m.import_title })).toBeVisible();

	await page.getByLabel(m.import_album_name, { exact: true }).fill(ALBUM);
	await page.getByRole('button', { name: m.import_start }).click();

	await expect(page).toHaveURL(/\/import\/sessions\/[0-9a-f-]+$/);
	await expect(page.getByRole('heading', { name: ALBUM })).toBeVisible();
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_active);
	await expect(page.getByTestId('photo-count')).toHaveText('0');
});

test('a second start is refused while one is open', async () => {
	await page.goto('/import');
	await page.getByLabel(m.import_album_name, { exact: true }).fill('Other');
	await page.getByRole('button', { name: m.import_start }).click();
	await expect(page.getByRole('alert')).toHaveText(m.error_session_open);
	await expect(page).toHaveURL(/\/import$/);
});

test('stop ends the session', async () => {
	await page.getByRole('link', { name: new RegExp(ALBUM) }).click();
	await page.getByRole('button', { name: m.session_stop, exact: true }).click();
	await expect(page.getByTestId('session-state')).not.toHaveText(m.session_state_active);
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_closed, {
		timeout: 20_000
	});
	await expect(page.getByRole('button', { name: m.session_stop, exact: true })).toHaveCount(0);
});

test('the first album is offered as an existing album', async () => {
	await page.goto('/import');
	await pick(page, m.import_album_existing, ALBUM);
	await expect(page.getByLabel(m.import_album_name, { exact: true })).toHaveCount(0);
	await page.getByRole('button', { name: m.import_start }).click();
	await expect(page.getByRole('heading', { name: ALBUM })).toBeVisible();
	await page.getByRole('button', { name: m.session_stop, exact: true }).click();
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_closed, {
		timeout: 20_000
	});
});

test('phone layout', async () => {
	await page.setViewportSize({ width: 360, height: 740 });
	for (const path of ['/import']) {
		await page.goto(path);
		await expect(page.getByRole('heading', { name: m.import_title })).toBeVisible();
		const width = await page.evaluate(() => document.documentElement.scrollWidth);
		expect(width, path).toBeLessThanOrEqual(360);
	}
});

test('viewers have no import entry', async ({ browser }, testInfo) => {
	const { baseURL, locale } = testInfo.project.use;
	await page.request.post('/api/v1/users', {
		headers: { 'X-Umseitig': '1' },
		data: {
			username: 'viewer1',
			display_name: 'Viewer',
			role: 'viewer',
			language: testInfo.project.name,
			password: PASSWORD
		}
	});
	const context = await browser.newContext({ baseURL, locale });
	const viewer = await context.newPage();
	await viewer.goto('/login');
	await viewer.getByLabel(m.field_username, { exact: true }).fill('viewer1');
	await viewer.getByLabel(m.field_password, { exact: true }).fill(PASSWORD);
	await viewer.getByRole('button', { name: m.login_submit }).click();
	await expect(viewer.getByText(m.photos_empty)).toBeVisible();
	await expect(viewer.getByRole('link', { name: m.nav_import })).toHaveCount(0);
	await viewer.goto('/import');
	await expect(viewer).toHaveURL(/\/$/);
	await context.close();
});
