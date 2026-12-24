import { expect, test, type BrowserContext, type Page, type Route } from '@playwright/test';
import { adminContext, messagesOf, userContext, type Messages } from './library';

// The backend cannot reach a model server here, so the answers of the AI routes are made up by
// the test: a small model server that is first unknown, then downloading, then ready.
test.describe.configure({ mode: 'serial' });

let m: Messages;
let admin: BrowserContext;
let editor: BrowserContext;

type Reader = {
	slot: string;
	configured: boolean;
	url: string;
	model: string;
	has_key: boolean;
	enabled: boolean;
	external: boolean;
	external_confirmed: boolean;
	from_config: boolean;
	vision_ok: boolean;
	models: string[] | null;
	cloud_models: string[];
};

const empty = (slot: string): Reader => ({
	slot,
	configured: false,
	url: '',
	model: '',
	has_key: false,
	enabled: false,
	external: false,
	external_confirmed: false,
	from_config: false,
	vision_ok: false,
	models: null,
	cloud_models: []
});

const OFFERED = ['gemma-4-e4b', 'gpt-4o-mini'];
const EXTERNAL = 'https://gpu.example.com/v1';

type Body = Record<string, unknown>;

// What the routes answer, and what the page sent them.
async function mockAi(page: Page) {
	const readers: Record<string, Reader> = {
		reader_1: empty('reader_1'),
		reader_2: empty('reader_2')
	};
	let settings = { auto_save_dates: false, image_long_edge: 2048 };
	// the model server downloads until the test says it is ready
	const control = { ready: false };
	const sent: { method: string; path: string; body: Body | null }[] = [];

	const json = (route: Route, data: unknown, status = 200) =>
		route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(data) });

	await page.route('**/api/v1/ai/**', async (route) => {
		const request = route.request();
		const path = new URL(request.url()).pathname.replace('/api/v1', '');
		const method = request.method();
		const body = request.postDataJSON() as Body | null;
		if (method !== 'GET') sent.push({ method, path, body });
		const slot = /\/readers\/(reader_\d)/.exec(path)?.[1];

		if (path === '/ai/status') {
			const state = (reader: Reader) =>
				!reader.configured
					? { slot: reader.slot, configured: false, state: 'off' }
					: {
							slot: reader.slot,
							configured: true,
							enabled: reader.enabled,
							state: control.ready ? 'ready' : 'downloading',
							progress: control.ready ? null : 0.4,
							reachable: true,
							waiting: false,
							next_try_at: null,
							last_error: reader.slot === 'reader_2' ? 'ConnectError: <b>no route</b>' : null
						};
			return json(route, {
				readers: Object.values(readers).map(state),
				queue: { queued: 3, running: 1, failed: 0 }
			});
		}
		if (path === '/ai/settings') {
			if (method === 'PUT') settings = { ...settings, ...(body as typeof settings) };
			return json(route, settings);
		}
		if (path === '/ai/analyse') return json(route, { queued: 12 });
		if (!slot) return route.fallback();
		const reader = readers[slot];
		if (path.endsWith('/vision-check')) {
			reader.vision_ok = true;
			return json(route, { ok: true, answer: 'word', stored: true });
		}
		if (method === 'GET') return json(route, reader);

		const url = ((body?.url as string | undefined) ?? reader.url).trim();
		const model = (body?.model as string | undefined) ?? reader.model;
		const external = url === EXTERNAL;
		const confirmed =
			(body?.external_confirmed as boolean | undefined) ?? reader.external_confirmed;
		if (external && !confirmed)
			return json(route, { detail: 'external_confirmation_required' }, 422);
		if (!OFFERED.includes(model))
			return json(route, { detail: 'model_not_offered', models: OFFERED }, 422);
		const changed = url !== reader.url || model !== reader.model;
		const enabled = (body?.enabled as boolean | undefined) ?? reader.enabled;
		if (enabled && !(changed ? false : reader.vision_ok)) {
			return json(route, { detail: 'vision_check_required' }, 409);
		}
		Object.assign(reader, {
			configured: true,
			url,
			model,
			enabled,
			external,
			external_confirmed: confirmed,
			vision_ok: changed ? false : reader.vision_ok,
			models: OFFERED,
			cloud_models: ['gpt-4o-mini']
		});
		return json(route, reader);
	});
	return { sent, control };
}

test.beforeAll(async ({ browser }, testInfo) => {
	m = messagesOf(testInfo);
	admin = await adminContext(browser, testInfo);
	editor = await userContext(browser, testInfo, admin, 'aieditor', 'editor');
});

test.afterAll(async () => {
	await Promise.all([admin, editor].map((context) => context.close()));
});

test('only admins reach the AI settings', async () => {
	const page = await editor.newPage();
	await page.goto('/admin/ai');
	await expect(page).toHaveURL(/\/$/);
	await expect(page.getByRole('link', { name: m.ai_title })).toHaveCount(0);
	await page.close();
});

test('a reader is saved, checked for vision and enabled, and its status shows progress', async () => {
	const page = await admin.newPage();
	await page.setViewportSize({ width: 1280, height: 900 });
	const { sent, control } = await mockAi(page);
	await page.goto('/admin/ai');
	await expect(page.getByRole('heading', { name: m.ai_title, level: 1 })).toBeVisible();

	const one = page.getByTestId('reader-1');
	const two = page.getByTestId('reader-2');
	// nothing can be enabled before it is saved and checked
	await expect(one.getByTestId('enable')).toBeDisabled();
	await expect(one.getByTestId('vision-check')).toBeDisabled();
	// auto-save needs a second reader
	await expect(page.getByTestId('second-reader')).toBeVisible();
	await expect(page.getByRole('switch', { name: m.ai_auto_save })).toBeDisabled();

	// a name the server does not offer: its names come back as a choice
	await one.getByLabel(m.ai_reader_url).fill('http://models:8080/v1');
	await one.getByLabel(m.ai_reader_model).fill('gemma');
	await one.getByRole('button', { name: m.save, exact: true }).click();
	await expect(one.getByTestId('reader-problem')).toHaveText(m.error_model_not_offered);
	await one.getByLabel(m.ai_reader_model).click();
	await page.getByRole('option', { name: 'gemma-4-e4b' }).click();
	await one.getByRole('button', { name: m.save, exact: true }).click();
	await expect(one.getByTestId('reader-message')).toHaveText(m.ai_reader_saved);
	// a model that looks like a cloud model is warned about
	await expect(one.getByTestId('cloud')).toContainText('gpt-4o-mini');

	// the status: downloading with a progress value, then ready
	await expect(one.getByTestId('reader-progress')).toHaveAttribute('value', '40');
	control.ready = true;
	await expect(one.getByTestId('reader-status')).toContainText(m.ai_state_ready, {
		timeout: 20_000
	});
	await expect(page.getByTestId('ai-queue')).toContainText('3');

	// vision check, then enable
	await expect(one.getByTestId('enable')).toBeDisabled();
	await one.getByTestId('vision-check').click();
	await expect(one.getByTestId('reader-message')).toHaveText(m.ai_vision_ok);
	await one.getByTestId('enable').click();
	await expect(one.getByTestId('disable')).toBeVisible();
	const puts = sent.filter((call) => call.method === 'PUT' && call.path.endsWith('reader_1'));
	// saved disabled, then enabled: the enable is a PUT of its own after the check
	expect(puts.at(-2)?.body?.enabled).toBe(false);
	expect(puts.at(-1)?.body).toEqual({ enabled: true });

	// still one reader: the switch is off and says why
	await expect(page.getByRole('switch', { name: m.ai_auto_save })).toBeDisabled();

	// an address outside the network needs a confirmation; what a server answers is shown as text
	await two.getByLabel(m.ai_reader_url).fill(EXTERNAL);
	await two.getByLabel(m.ai_reader_model).fill('gemma-4-e4b');
	await two.getByRole('button', { name: m.save, exact: true }).click();
	await expect(two.getByTestId('reader-problem')).toHaveText(
		m.error_external_confirmation_required
	);
	await expect(two.getByTestId('external')).toBeVisible();
	await two.getByLabel(m.ai_external_confirm).check();
	await two.getByRole('button', { name: m.save, exact: true }).click();
	await expect(two.getByTestId('reader-message')).toHaveText(m.ai_reader_saved);
	await two.getByTestId('vision-check').click();
	await two.getByTestId('enable').click();
	await expect(two.getByTestId('disable')).toBeVisible();
	await expect(two.getByTestId('reader-error')).toContainText('<b>no route</b>');
	await expect(two.getByTestId('reader-error').locator('b')).toHaveCount(0);

	// two readers: auto-save can be switched on, and the conditions are explained
	const auto = page.getByRole('switch', { name: m.ai_auto_save });
	await expect(auto).toBeEnabled();
	await expect(page.getByText(m.ai_auto_c1)).toBeVisible();
	await auto.click();
	await expect
		.poll(() =>
			sent.some((call) => call.path === '/ai/settings' && call.body?.auto_save_dates === true)
		)
		.toBe(true);

	// the image size
	await page.getByLabel(m.ai_edge).fill('1600');
	await page.getByTestId('ai-settings').getByRole('button', { name: m.save, exact: true }).click();
	await expect
		.poll(() =>
			sent.some((call) => call.path === '/ai/settings' && call.body?.image_long_edge === 1600)
		)
		.toBe(true);

	// analyse the library again, after a confirmation
	await page.getByTestId('analyse-library').click();
	await page.getByRole('dialog').getByRole('button', { name: m.ai_analyse_library }).click();
	await expect(page.getByText(m.ai_analyse_queued.replace('{count}', '12'))).toBeVisible();
	expect(sent.at(-1)).toMatchObject({ path: '/ai/analyse', body: { all: true } });
	await page.close();
});

test('the settings are usable on a phone and the About page names its sources', async () => {
	const page = await admin.newPage();
	await page.setViewportSize({ width: 360, height: 740 });
	await mockAi(page);
	await page.goto('/admin/ai');
	await expect(page.getByTestId('reader-1')).toBeVisible();
	expect(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)).toBe(
		false
	);
	await page.goto('/about');
	for (const credit of [
		'geonames',
		'orientation',
		'onnxruntime',
		'exiftool',
		'llamacpp',
		'gemma',
		'webdav'
	]) {
		await expect(page.getByTestId(`credit-${credit}`)).toBeVisible();
	}
	await expect(page.getByTestId('credit-geonames')).toContainText('CC BY 4.0');
	await expect(page.getByTestId('credit-gemma')).toContainText('Apache-2.0');
	const licences = page.getByTestId('third-party-licenses');
	const response = await page.request.get((await licences.getAttribute('href'))!);
	expect(response.ok()).toBe(true);
	expect(await response.text()).toContain('maplibre-gl');
	expect(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)).toBe(
		false
	);
	await page.close();
});
