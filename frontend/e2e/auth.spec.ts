import { readFileSync } from 'node:fs';
import { expect, test, type Browser, type Page, type TestInfo } from '@playwright/test';
import { PHONE, adminContext, expectAccessible, userContext } from './library';

type Messages = Record<string, string>;

const load = (locale: string) =>
	JSON.parse(readFileSync(`messages/${locale}.json`, 'utf8')) as Messages;
const messages = { en: load('en'), de: load('de') };

const PASSWORD = 'correct-horse-battery';

test.describe.configure({ mode: 'serial' });

let page: Page;
let m: Messages;
let other: Messages;
let ownName: string;
let otherName: string;

async function newPage(browser: Browser, testInfo: TestInfo) {
	const { baseURL, locale } = testInfo.project.use;
	const context = await browser.newContext({ baseURL, locale });
	return context.newPage();
}

async function pick(p: Page, label: string, option: string) {
	await p.getByLabel(label, { exact: true }).click();
	await p.getByRole('option', { name: option, exact: true }).click();
}

async function login(p: Page, username: string, password: string) {
	await p.getByLabel(m.field_username, { exact: true }).fill(username);
	await p.getByLabel(m.field_password, { exact: true }).fill(password);
	await p.getByRole('button', { name: m.login_submit }).click();
}

// A page without a session cannot be in the a11y spec: it is checked here, on desktop and phone.
async function expectAccessibleOnBoth(p: Page, testInfo: TestInfo, label: string) {
	await expectAccessible(p, testInfo, `${label} desktop`);
	const desktop = p.viewportSize();
	await p.setViewportSize(PHONE);
	await expectAccessible(p, testInfo, `${label} phone`);
	const width = await p.evaluate(() => document.documentElement.scrollWidth);
	expect(width, `${label} scrolls sideways at ${PHONE.width} px`).toBeLessThanOrEqual(PHONE.width);
	if (desktop) await p.setViewportSize(desktop);
}

test.beforeAll(async ({ browser }, testInfo) => {
	const name = testInfo.project.name === 'de' ? 'de' : 'en';
	m = messages[name];
	other = messages[name === 'de' ? 'en' : 'de'];
	ownName = name === 'de' ? 'Deutsch' : 'English';
	otherName = name === 'de' ? 'English' : 'Deutsch';
	page = await newPage(browser, testInfo);
});

test.afterAll(async () => {
	await page.context().close();
});

// eslint-disable-next-line no-empty-pattern -- Playwright wants a destructured first argument
test('setup creates the first admin', async ({}, testInfo) => {
	await page.goto('/');
	await expect(page).toHaveURL(/\/setup$/);
	await expect(page.getByRole('heading', { name: m.setup_title })).toBeVisible();
	await expectAccessibleOnBoth(page, testInfo, '/setup');

	await page.getByLabel(m.field_username, { exact: true }).fill('admin');
	await page.getByLabel(m.field_display_name, { exact: true }).fill('Admin');
	await page.getByLabel(m.field_password, { exact: true }).fill(PASSWORD);
	await page.getByLabel(m.field_password_repeat, { exact: true }).fill(PASSWORD);
	await page.getByRole('button', { name: m.setup_submit }).click();

	await expect(page).toHaveURL(/\/$/);
	await expect(page.getByRole('heading', { name: m.photos_title })).toBeVisible();
});

// eslint-disable-next-line no-empty-pattern -- Playwright wants a destructured first argument
test('logout and login', async ({}, testInfo) => {
	await page.getByRole('button', { name: m.user_menu }).click();
	await page.getByRole('menuitem', { name: m.logout }).click();
	await expect(page).toHaveURL(/\/login/);
	await expect(page.getByRole('heading', { name: m.login_title })).toBeVisible();
	await expectAccessibleOnBoth(page, testInfo, '/login');

	await login(page, 'admin', 'wrong-password-1');
	await expect(page.getByRole('alert')).toHaveText(m.error_invalid_credentials);

	await login(page, 'admin', PASSWORD);
	await expect(page).toHaveURL(/\/$/);
	await expect(page.getByRole('heading', { name: m.photos_title })).toBeVisible();
});

test('a login returns to the page it was asked for, query string included', async ({
	browser
}, testInfo) => {
	const guest = await newPage(browser, testInfo);
	await guest.goto('/settings?next-test=1');
	await expect(guest).toHaveURL(/\/login\?next=%2Fsettings%3Fnext-test%3D1$/);
	await login(guest, 'admin', PASSWORD);
	await expect(guest).toHaveURL(/\/settings\?next-test=1$/);

	await guest.context().clearCookies();
	await guest.goto('/?undated=1');
	await expect(guest).toHaveURL(/\/login\?next=%2F%3Fundated%3D1$/);
	await login(guest, 'admin', PASSWORD);
	await expect(guest).toHaveURL(/\/\?undated=1$/);

	await guest.context().clearCookies();
	await guest.goto('/login?next=%2F%5Cevil.test');
	await login(guest, 'admin', PASSWORD);
	await expect(guest).toHaveURL(/\/$/);
	await guest.context().close();
});

test('admin creates an editor', async ({ browser }, testInfo) => {
	await page.getByRole('link', { name: m.nav_settings }).click();
	await page.goto('/admin/users');
	await page.getByRole('button', { name: m.users_create }).click();

	const dialog = page.getByRole('dialog');
	const username = dialog.getByLabel(m.field_username, { exact: true });
	await expect(username).toHaveAccessibleDescription(m.field_username_hint);
	await username.fill('Editor1');
	expect(await username.evaluate((el: HTMLInputElement) => el.validity.patternMismatch)).toBe(true);
	await username.fill('editor1');
	await dialog.getByLabel(m.field_display_name, { exact: true }).fill('Editor One');
	await pick(page, m.field_role, m.role_editor);
	await dialog.getByLabel(m.field_password, { exact: true }).fill(PASSWORD);
	await dialog.getByRole('button', { name: m.create }).click();
	await expect(page.getByRole('row', { name: /editor1/ })).toBeVisible();

	// A second create with the same name is rejected and the dialog stays open.
	await page.getByRole('button', { name: m.users_create }).click();
	await dialog.getByLabel(m.field_username, { exact: true }).fill('editor1');
	await dialog.getByLabel(m.field_display_name, { exact: true }).fill('Again');
	await dialog.getByLabel(m.field_password, { exact: true }).fill(PASSWORD);
	await dialog.getByRole('button', { name: m.create }).click();
	await expect(dialog.getByRole('alert')).toHaveText(m.error_username_taken);
	await page.keyboard.press('Escape');

	// The only admin cannot be demoted.
	await page.getByRole('button', { name: `${m.users_edit}: admin` }).click();
	await pick(page, m.field_role, m.role_viewer);
	await dialog.getByRole('button', { name: m.save }).click();
	await expect(dialog.getByRole('alert')).toHaveText(m.error_last_admin);
	await page.keyboard.press('Escape');

	const editor = await newPage(browser, testInfo);
	await editor.goto('/');
	await expect(editor).toHaveURL(/\/login/);
	await login(editor, 'editor1', PASSWORD);
	await expect(editor.getByRole('heading', { name: m.photos_title })).toBeVisible();
	await editor.getByRole('link', { name: m.nav_settings }).click();
	await expect(editor.getByRole('heading', { name: m.settings_title })).toBeVisible();
	await expect(editor.getByRole('link', { name: m.nav_users })).toHaveCount(0);
	await editor.goto('/admin/users');
	await expect(editor).toHaveURL(/\/$/);
	await editor.context().close();
});

test('a viewer and an editor see no admin page or link', async ({ browser }, testInfo) => {
	const admin = await adminContext(browser, testInfo);
	for (const role of ['editor', 'viewer'] as const) {
		const context = await userContext(browser, testInfo, admin, `noadmin-${role}`, role);
		const p = await context.newPage();
		await p.goto('/settings');
		await expect(p.getByRole('tab', { name: m.settings_account })).toHaveAttribute(
			'aria-selected',
			'true'
		);
		await expect(p.locator('a[href^="/admin"]')).toHaveCount(0);
		await p.getByRole('button', { name: m.user_menu }).click();
		await expect(p.getByRole('menuitem', { name: m.nav_settings })).toBeVisible();
		await expect(p.getByRole('menuitem', { name: m.nav_admin })).toHaveCount(0);
		await expect(p.getByRole('menuitemradio')).toHaveCount(0); // no theme in the menu
		await p.keyboard.press('Escape');
		for (const path of [
			'/admin',
			'/admin/users',
			'/admin/targets',
			'/admin/export',
			'/admin/ai',
			'/admin/signin'
		]) {
			await p.goto(path);
			await expect(p, `${role} ${path}`).toHaveURL(/\/$/);
		}
		await context.close();
	}
	await admin.close();
});

test('an admin reaches every admin tab from the user menu, keyboard only', async () => {
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.goto('/');
	await page.getByRole('button', { name: m.user_menu }).focus();
	await page.keyboard.press('Enter');
	await page.getByRole('menuitem', { name: m.nav_admin }).press('Enter');
	await expect(page).toHaveURL(/\/admin\/users$/);
	const tabs = page.getByRole('tablist', { name: m.admin_tabs });
	for (const name of [
		m.nav_users,
		m.targets_title,
		m.export_settings_title,
		m.ai_title,
		m.settings_signin
	]) {
		await expect(tabs.getByRole('tab', { name })).toBeVisible();
	}
	await tabs.getByRole('tab', { name: m.nav_users }).focus();
	await page.keyboard.press('ArrowRight');
	await expect(tabs.getByRole('tab', { name: m.targets_title })).toBeFocused();
	await page.keyboard.press('Enter');
	await expect(page).toHaveURL(/\/admin\/targets$/);
	await expect(tabs.getByRole('tab', { name: m.targets_title })).toHaveAttribute(
		'aria-selected',
		'true'
	);
	// the focus stays on the tabs, on the active one
	await expect(tabs.getByRole('tab', { name: m.targets_title })).toBeFocused();
	await page.keyboard.press('ArrowRight');
	await page.keyboard.press('Enter');
	await expect(page).toHaveURL(/\/admin\/export$/);
	await expect(tabs.getByRole('tab', { name: m.export_settings_title })).toBeFocused();
});

test('the old settings addresses lead to the new pages', async () => {
	for (const [old, now] of [
		['users', '/admin/users'],
		['targets', '/admin/targets'],
		['export', '/admin/export'],
		['ai', '/admin/ai'],
		['signin', '/admin/signin'],
		['tags', '/tags']
	]) {
		await page.goto(`/settings/${old}`);
		await expect(page, old).toHaveURL(new RegExp(`${now}$`));
	}
	await page.goto('/settings/nothing');
	await expect(page.getByRole('heading', { name: '404' })).toBeVisible();
});

test('the theme is chosen in the settings and kept after a reload', async () => {
	await page.goto('/settings');
	await pick(page, m.theme_label, m.theme_dark);
	await expect(page.locator('html')).toHaveClass(/dark/);
	await page.reload();
	await expect(page.locator('html')).toHaveClass(/dark/);
	await pick(page, m.theme_label, m.theme_system);
});

test('language switch', async () => {
	await page.goto('/settings');
	await page.evaluate(() => ((window as unknown as { stay: boolean }).stay = true));

	await pick(page, m.field_language, otherName);
	await expect(page.getByRole('link', { name: other.nav_photos })).toBeVisible();
	expect(await page.evaluate(() => (window as unknown as { stay?: boolean }).stay)).toBe(true);

	await page.reload();
	await expect(page.getByRole('link', { name: other.nav_photos })).toBeVisible();

	await pick(page, other.field_language, ownName);
	await expect(page.getByRole('link', { name: m.nav_photos })).toBeVisible();
});

// Everything a finger taps: buttons, fields, selects and menu entries.
async function expectTouchTargets(p: Page, where: string) {
	const targets = p.locator(
		'button:not([role=switch]):visible, a[data-slot=button]:visible, [data-slot=input]:visible, [role^=menuitem]:visible'
	);
	expect(await targets.count(), where).toBeGreaterThan(0);
	for (const target of await targets.all()) {
		const box = await target.boundingBox();
		expect(box?.height, where).toBeGreaterThanOrEqual(44);
		expect(box?.width, where).toBeGreaterThanOrEqual(44);
	}
}

test('phone layout', async () => {
	await page.setViewportSize({ width: 360, height: 740 });
	for (const path of [
		'/',
		'/settings',
		'/admin/targets',
		'/admin/export',
		'/admin/ai',
		'/admin/signin',
		'/admin/users'
	]) {
		await page.goto(path);
		await expect(page.locator('aside')).toBeHidden();
		await expect(page.getByRole('navigation', { name: m.nav_main })).toHaveCount(1);
		await expect(page.getByRole('navigation', { name: m.nav_main })).toBeVisible();
		const width = await page.evaluate(() => document.documentElement.scrollWidth);
		expect(width, path).toBeLessThanOrEqual(360);
		await expectTouchTargets(page, path);
		for (const tab of await page.getByRole('tab').all()) {
			expect((await tab.boundingBox())?.height, path).toBeGreaterThanOrEqual(44);
		}
	}

	await page.getByRole('button', { name: m.user_menu }).click();
	await expect(page.getByRole('menuitem', { name: m.nav_settings })).toBeVisible();
	await expect(page.getByRole('menuitem', { name: m.nav_admin })).toBeVisible();
	await expect(page.getByRole('menuitem', { name: m.logout })).toBeVisible();
	await expectTouchTargets(page, 'user menu');
	await page.keyboard.press('Escape');

	await page.getByRole('button', { name: m.users_create }).click();
	const close = page.getByRole('dialog').getByRole('button', { name: m.close, exact: true });
	await expect(close).toBeVisible();
	await expectTouchTargets(page, 'dialog');
	await page.keyboard.press('Escape');

	// the switch itself is small; its label is the 44 px target
	await page.getByRole('button', { name: `${m.users_edit}: admin` }).click();
	const label = page.getByRole('dialog').getByText(m.field_disabled, { exact: true });
	await expect(label).toBeVisible();
	await expectTouchTargets(page, 'edit dialog');
	const box = await label.boundingBox();
	expect(box?.height).toBeGreaterThanOrEqual(44);
	expect(box?.width).toBeGreaterThanOrEqual(44);
	await page.keyboard.press('Escape');
});

test('phone: the login page has big enough targets and survives a network error', async ({
	browser
}, testInfo) => {
	const guest = await newPage(browser, testInfo);
	await guest.setViewportSize({ width: 360, height: 740 });
	await guest.goto('/login');
	await expect(guest.getByRole('heading', { name: m.login_title })).toBeVisible();
	await expectTouchTargets(guest, '/login');

	await guest.route('**/api/v1/auth/login', (route) => route.abort());
	await login(guest, 'admin', PASSWORD);
	await expect(guest.getByRole('alert')).toHaveText(m.error_unknown);
	await expect(guest.getByRole('button', { name: m.login_submit })).toBeEnabled();
	await guest.context().close();
});

test('a language that could not be saved is not shown as the language', async () => {
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.goto('/settings');
	await page.route('**/api/v1/users/me', (route) =>
		route.request().method() === 'PATCH' ? route.abort() : route.fallback()
	);
	await pick(page, m.field_language, otherName);
	await expect(page.getByRole('alert')).toHaveText(m.error_unknown);
	await expect(page.getByLabel(m.field_language, { exact: true })).toHaveText(ownName);
	await page.unroute('**/api/v1/users/me');
});
