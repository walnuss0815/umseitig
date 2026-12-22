import { expect, test, type Page } from '@playwright/test';
import { PHONE, language, messagesOf, type Messages } from './library';

// The server of these projects has no OIDC provider: the API answers are mocked per test, the
// backend side is covered by its own tests.
type Config = { oidc_enabled: boolean; button_label: string; local_login: boolean };

const SSO = { oidc_enabled: true, button_label: 'Sign in with Dex', local_login: true };
const KEPT = { code: 'last_admin_kept', user: 'Alice Example' };
const SSO_ONLY = { ...SSO, local_login: false };
const ISSUER = 'https://dex.example.test/dex';
const ADMIN_ID = '11111111-1111-4111-8111-111111111111';
const OIDC_ID = '22222222-2222-4222-8222-222222222222';
const OIDC_CODES = [
	'invalid_state',
	'provider_error',
	'token_exchange',
	'invalid_token',
	'unavailable',
	'no_group',
	'no_admin_yet',
	'disabled',
	'conflict',
	'rate_limited'
];

let m: Messages;
let lang: string;

// eslint-disable-next-line no-empty-pattern -- Playwright wants a destructured first argument
test.beforeEach(({}, testInfo) => {
	m = messagesOf(testInfo);
	lang = language(testInfo);
});

const user = (id: string, username: string, role: string, oidc: boolean) => ({
	id,
	username,
	display_name: username,
	email: null,
	role,
	language: lang,
	disabled: false,
	oidc
});

async function loggedOut(page: Page, setupNeeded = false) {
	await page.route('**/api/v1/users/me', (route) =>
		route.fulfill({ status: 401, json: { detail: 'not_authenticated' } })
	);
	await page.route('**/api/v1/setup', (route) => route.fulfill({ json: { needed: setupNeeded } }));
}

const config = (page: Page, body: Config) =>
	page.route('**/api/v1/auth/config', (route) => route.fulfill({ json: body }));

const loginLink = (page: Page, label = SSO.button_label) => page.getByRole('link', { name: label });
const overflows = (page: Page) =>
	page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);

test('the login page without OIDC is the password form only', async ({ page }) => {
	await loggedOut(page);
	await page.goto('/login');
	await expect(page.getByRole('heading', { name: m.login_title })).toBeVisible();
	await expect(page.getByLabel(m.field_username, { exact: true })).toBeVisible();
	await expect(page.getByRole('button', { name: m.login_submit })).toBeVisible();
	await expect(page.getByRole('link')).toHaveCount(0);
	await expect(page.getByText(m.login_or, { exact: true })).toHaveCount(0);
});

test('the login page falls back to the password form when the config fails', async ({ page }) => {
	await loggedOut(page);
	await page.route('**/api/v1/auth/config', (route) => route.abort());
	await page.goto('/login');
	await expect(page.getByRole('button', { name: m.login_submit })).toBeVisible();
	await expect(page.getByRole('link')).toHaveCount(0);
});

test('the login page offers OIDC next to the password form', async ({ page }) => {
	await loggedOut(page);
	await config(page, SSO);
	await page.goto('/login?next=%2Falbums');
	await expect(loginLink(page)).toHaveAttribute(
		'href',
		'/api/v1/auth/oidc/start?return_to=%2Falbums'
	);
	await expect(page.getByText(m.login_or, { exact: true })).toBeVisible();
	await expect(page.getByRole('button', { name: m.login_submit })).toBeVisible();

	await page.goto('/login?next=https%3A%2F%2Fevil.test%2F');
	await expect(loginLink(page)).toHaveAttribute('href', '/api/v1/auth/oidc/start?return_to=%2F');
});

test('with local login off the login page has no password form', async ({ page }) => {
	await loggedOut(page);
	await config(page, SSO_ONLY);
	await page.goto('/login');
	await expect(loginLink(page)).toBeVisible();
	await expect(page.getByText(m.login_oidc_only)).toBeVisible();
	await expect(page.getByLabel(m.field_password, { exact: true })).toHaveCount(0);
	await expect(page.getByRole('button', { name: m.login_submit })).toHaveCount(0);
});

test('the login page explains every OIDC error code', async ({ page }) => {
	await loggedOut(page);
	await config(page, SSO);
	for (const code of OIDC_CODES) {
		await page.goto(`/login?oidc_error=${code}`);
		await expect(page.getByRole('alert')).toHaveText(m[`oidc_error_${code}`]);
	}
	await page.goto('/login?oidc_error=something_new');
	await expect(page.getByRole('alert')).toHaveText(m.error_unknown);
});

test('a refused password login says that password login is off', async ({ page }) => {
	await loggedOut(page);
	await page.route('**/api/v1/auth/login', (route) =>
		route.fulfill({ status: 403, json: { detail: 'local_login_disabled' } })
	);
	await page.goto('/login');
	await page.getByLabel(m.field_username, { exact: true }).fill('admin');
	await page.getByLabel(m.field_password, { exact: true }).fill('correct-horse-battery');
	await page.getByRole('button', { name: m.login_submit }).click();
	await expect(page.getByRole('alert')).toHaveText(m.error_local_login_disabled);
});

test('phone: the OIDC login page fits and its button is big enough', async ({ page }) => {
	await page.setViewportSize(PHONE);
	await loggedOut(page);
	await config(page, SSO);
	await page.goto('/login?oidc_error=no_group');
	expect(await overflows(page)).toBe(false);
	const box = await loginLink(page).boundingBox();
	expect(box?.height).toBeGreaterThanOrEqual(44);
	expect(box?.width).toBeGreaterThanOrEqual(44);
});

test('the setup page respects the config', async ({ page }) => {
	await loggedOut(page, true);
	await page.goto('/setup');
	await expect(page.getByRole('button', { name: m.setup_submit })).toBeVisible();
	await expect(page.getByRole('link')).toHaveCount(0);

	await config(page, SSO);
	await page.goto('/setup');
	await expect(loginLink(page)).toBeVisible();
	await expect(page.getByText(m.setup_oidc_hint)).toBeVisible();
	await expect(page.getByRole('button', { name: m.setup_submit })).toBeVisible();

	await page.unroute('**/api/v1/auth/config');
	await config(page, SSO_ONLY);
	await page.goto('/setup');
	await expect(loginLink(page)).toBeVisible();
	await expect(page.getByText(m.setup_intro_oidc)).toBeVisible();
	await expect(page.getByText(m.setup_intro, { exact: true })).toHaveCount(0);
	await expect(page.getByText(m.setup_oidc_hint)).toHaveCount(0);
	await expect(page.getByRole('button', { name: m.setup_submit })).toHaveCount(0);
});

test('a refused first sign-in shows its reason on the setup page', async ({ page }) => {
	await loggedOut(page, true);
	await config(page, SSO);
	await page.goto('/login?oidc_error=no_admin_yet');
	await expect(page).toHaveURL(/\/setup\?oidc_error=no_admin_yet$/);
	await expect(page.getByRole('alert')).toHaveText(m.oidc_error_no_admin_yet);
});

type AuthSettings = {
	local_login: boolean;
	oidc_enabled: boolean;
	issuer: string;
	can_disable: boolean;
	warnings: { code: string; user: string }[];
};

async function adminSession(
	page: Page,
	settings: AuthSettings,
	{ refuse, password = false }: { refuse?: string; password?: boolean } = {}
) {
	await page.route('**/api/v1/users/me', (route) =>
		route.fulfill({ json: user(ADMIN_ID, 'alice', 'admin', !password) })
	);
	await page.route('**/api/v1/duplicates/count', (route) =>
		route.fulfill({ json: { open_count: 0 } })
	);
	await page.route('**/api/v1/suggestions/count', (route) =>
		route.fulfill({ json: { open_count: 0 } })
	);
	await page.route('**/api/v1/auth/config', (route) =>
		route.fulfill({
			json: {
				oidc_enabled: settings.oidc_enabled,
				button_label: SSO.button_label,
				local_login: settings.local_login
			}
		})
	);
	await page.route('**/api/v1/settings/auth', async (route) => {
		const request = route.request();
		if (request.method() === 'PUT') {
			const body = request.postDataJSON() as { local_login: boolean };
			if (refuse) return route.fulfill({ status: 409, json: { detail: refuse } });
			settings.local_login = body.local_login;
		}
		await route.fulfill({ json: settings });
	});
	await page.route('**/api/v1/settings/auth/warnings/last_admin_kept', (route) => {
		settings.warnings = [];
		return route.fulfill({ status: 204 });
	});
}

const settings = (extra: Partial<AuthSettings> = {}): AuthSettings => ({
	local_login: true,
	oidc_enabled: true,
	issuer: ISSUER,
	can_disable: true,
	warnings: [],
	...extra
});

test('the sign-in settings show the OIDC status and switch password login off', async ({
	page
}) => {
	const state = settings();
	await adminSession(page, state);
	await page.goto('/admin/signin');
	await expect(page.getByRole('heading', { name: m.signin_title })).toBeVisible();
	await expect(page.getByText(ISSUER)).toBeVisible();
	await expect(page.getByText(SSO.button_label)).toBeVisible();
	await expect(page.getByText(m.signin_rule_recovery)).toContainText(
		'docker compose exec umseitig umseitig admin enable-local-login'
	);
	await expect(page.locator('code')).toHaveText(
		'docker compose exec umseitig umseitig admin enable-local-login'
	);

	const toggle = page.getByRole('switch', { name: m.signin_local_switch });
	await expect(toggle).toBeChecked();
	await toggle.click();
	const dialog = page.getByRole('dialog', { name: m.signin_confirm_title });
	await dialog.getByRole('button', { name: m.check_cancel }).click();
	await expect(toggle).toBeChecked();
	expect(state.local_login).toBe(true);

	await toggle.click();
	await dialog.getByRole('button', { name: m.signin_confirm_action }).click();
	await expect(toggle).not.toBeChecked();
	expect(state.local_login).toBe(false);

	await toggle.click();
	await expect(toggle).toBeChecked();
	expect(state.local_login).toBe(true);
});

for (const code of ['not_oidc_session', 'oidc_not_enabled']) {
	test(`the sign-in settings explain the refusal ${code}`, async ({ page }) => {
		await adminSession(page, settings({ can_disable: false }), { refuse: code });
		await page.goto('/admin/signin');
		await expect(page.getByText(m.signin_not_oidc_session)).toBeVisible();
		const toggle = page.getByRole('switch', { name: m.signin_local_switch });
		await toggle.click();
		await page
			.getByRole('dialog', { name: m.signin_confirm_title })
			.getByRole('button', { name: m.signin_confirm_action })
			.click();
		await expect(page.getByRole('alert')).toHaveText(m[`error_${code}`]);
		await expect(toggle).toBeChecked();
	});
}

test('the sign-in settings say when OIDC is not set up', async ({ page }) => {
	await adminSession(page, settings({ oidc_enabled: false, issuer: '' }));
	await page.goto('/admin/signin');
	await expect(page.getByText(m.signin_oidc_off)).toBeVisible();
	await expect(page.getByRole('switch', { name: m.signin_local_switch })).toBeDisabled();
});

test('a kept last admin is a warning on the settings pages', async ({ page }) => {
	const text = m.signin_warning_last_admin_kept.replace('{user}', KEPT.user);
	await adminSession(page, settings({ warnings: [KEPT] }));
	await page.goto('/settings');
	await expect(page.getByRole('note')).toContainText(text);
	await page.getByRole('link', { name: m.signin_warning_link }).click();
	await expect(page).toHaveURL(/\/admin\/signin$/);
	await expect(page.getByRole('note')).toContainText(text);
});

test('an admin dismisses the warning', async ({ page }) => {
	await adminSession(page, settings({ warnings: [KEPT] }));
	await page.goto('/admin/signin');
	await page.getByRole('button', { name: m.signin_warning_dismiss }).click();
	await expect(page.getByRole('note')).toHaveCount(0);
	await page.goto('/settings');
	await expect(page.getByRole('note')).toHaveCount(0);
});

test('the password card is for password users while local login is on', async ({ page }) => {
	const card = page.getByRole('heading', { name: m.settings_password, exact: true });
	await adminSession(page, settings(), { password: true });
	await page.goto('/settings');
	await expect(card).toBeVisible();

	await page.unroute('**/api/v1/auth/config');
	await adminSession(page, settings({ local_login: false }), { password: true });
	await page.goto('/settings');
	await expect(page.getByRole('heading', { name: m.settings_profile })).toBeVisible();
	await expect(card).toHaveCount(0);
});

test('an OIDC user has no password card', async ({ page }) => {
	await adminSession(page, settings());
	await page.goto('/settings');
	await expect(page.getByRole('heading', { name: m.settings_profile })).toBeVisible();
	await expect(page.getByRole('heading', { name: m.settings_password, exact: true })).toHaveCount(
		0
	);
});

test('without a configured label the button says so in the page language', async ({ page }) => {
	await loggedOut(page);
	await config(page, { ...SSO, button_label: '' });
	await page.goto('/login');
	await expect(loginLink(page, m.login_oidc)).toBeVisible();
});

test('phone: the sign-in settings fit and have big enough targets', async ({ page }) => {
	await page.setViewportSize(PHONE);
	await adminSession(page, settings({ warnings: [KEPT] }));
	await page.goto('/admin/signin');
	await expect(page.getByRole('heading', { name: m.signin_title })).toBeVisible();
	expect(await overflows(page)).toBe(false);
	const label = page.getByText(m.signin_local_switch, { exact: true });
	const box = await label.boundingBox();
	expect(box?.height).toBeGreaterThanOrEqual(44);
	await page.goto('/settings');
	expect(await overflows(page)).toBe(false);
});

test('the user list marks OIDC users and has no password reset for them', async ({ page }) => {
	await page.setViewportSize(PHONE);
	await adminSession(page, settings());
	await page.route('**/api/v1/users', (route) =>
		route.fulfill({
			json: [user(ADMIN_ID, 'alice', 'admin', true), user(OIDC_ID, 'bob', 'viewer', false)]
		})
	);
	await page.goto('/admin/users');
	const alice = page.getByRole('row', { name: /alice/ });
	const bob = page.getByRole('row', { name: /bob/ });
	await expect(alice.getByText(m.users_oidc, { exact: true })).toBeVisible();
	await expect(bob.getByText(m.users_oidc, { exact: true })).toHaveCount(0);
	await expect(page.getByRole('button', { name: `${m.users_reset_password}: alice` })).toHaveCount(
		0
	);
	await expect(page.getByRole('button', { name: `${m.users_reset_password}: bob` })).toBeVisible();
	expect(await overflows(page)).toBe(false);

	await page.getByRole('button', { name: `${m.users_edit}: alice` }).click();
	await expect(page.getByRole('dialog').getByText(m.users_oidc_hint)).toBeVisible();
});
