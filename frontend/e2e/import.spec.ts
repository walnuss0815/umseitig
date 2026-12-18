import { readFileSync } from 'node:fs';
import { extname, join } from 'node:path';
import { expect, test, type Locator, type Page } from '@playwright/test';

type Messages = Record<string, string>;

const load = (locale: string) =>
	JSON.parse(readFileSync(`messages/${locale}.json`, 'utf8')) as Messages;
const messages = { en: load('en'), de: load('de') };

const PASSWORD = 'correct-horse-battery';
const ALBUM = 'Summer 1987';
const DESKTOP = { width: 1280, height: 800 };
const PHONE = { width: 360, height: 740 };
const MIME: Record<string, string> = {
	'.jpg': 'image/jpeg',
	'.png': 'image/png',
	'.tif': 'image/tiff'
};

// A generated scan (see global-setup.ts), shown to the app under the file name `as`.
const scan = (file: string, as: string) => ({
	name: as,
	mimeType: MIME[extname(file)],
	buffer: readFileSync(join(process.env.SCANS_DIR ?? '', file))
});

test.describe.configure({ mode: 'serial' });

let page: Page;
let m: Messages;

async function pick(p: Page, label: string, option: string) {
	await p.getByLabel(label, { exact: true }).click();
	await p.getByRole('option', { name: option, exact: true }).click();
}

async function upload(
	p: Page,
	album: string,
	mode: string,
	files: ReturnType<typeof scan>[],
	existing = false
) {
	await p.goto('/import/upload');
	await expect(p.getByRole('heading', { name: m.upload_title })).toBeVisible();
	if (existing) await pick(p, m.upload_album, album);
	else await p.getByLabel(m.import_album_name, { exact: true }).fill(album);
	await pick(p, m.import_mode, mode);
	await p.locator('input[type=file]').setInputFiles(files);
	await p.getByRole('button', { name: m.upload_submit }).click();
	await expect(p).toHaveURL(/\/import\/sessions\/[0-9a-f-]+$/, { timeout: 20_000 });
}

// Three single-page scans in scan order: one pair and a leftover image, which raises a warning.
const threeScans = () => [
	scan('front-0.jpg', 'scan1.jpg'),
	scan('back-0.jpg', 'scan2.jpg'),
	scan('front-1.png', 'scan3.png')
];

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

test('changes are announced and placeholders keep their text', async () => {
	const side = (n: number) => ({
		id: `00000000-0000-4000-8000-00000000000${n}`,
		file_name: `scan${n}.jpg`,
		is_blank: false,
		looks_like_photo: false,
		page_index: 0,
		preview_400: null,
		preview_2048: null
	});
	// Previews do not exist in this test, so every side shows its placeholder.
	await page.route(/\/api\/v1\/sessions\/[0-9a-f-]+$/, async (route) => {
		const response = await route.fetch();
		const body = (await response.json()) as Record<string, unknown>;
		body.loads = [
			{
				number: 1,
				closed: false,
				confirmed: false,
				pairs: [
					{ photo_id: crypto.randomUUID(), version: 1, front: side(1), back: side(2) },
					{ photo_id: crypto.randomUUID(), version: 1, front: side(3), back: null }
				],
				waiting_backs: [],
				warnings: [{ code: 'blank_front', file_id: null, side_id: side(3).id }]
			}
		];
		await route.fulfill({ response, json: body });
	});
	await page.goto('/import');
	await page.getByRole('link', { name: new RegExp(ALBUM) }).click();

	const status = m.session_status
		.replace('{count}', '2')
		.replace('{state}', m.session_state_active)
		.replace('{pending}', '0');
	await expect(page.getByRole('status').filter({ hasText: status })).toHaveCount(1);
	await expect(
		page.getByRole('alert').filter({ hasText: m.session_warnings_status.replace('{count}', '1') })
	).toHaveCount(1);

	await expect(page.getByRole('img')).toHaveCount(0);
	await expect(page.getByText(m.preview_pending)).toHaveCount(3);
	await expect(page.getByText(m.session_back_missing, { exact: true })).toBeVisible();
	await page.unroute(/\/api\/v1\/sessions\/[0-9a-f-]+$/);
});

test('a failed stop leaves the session usable', async () => {
	await page.goto('/import');
	await page.getByRole('link', { name: new RegExp(ALBUM) }).click();
	const stop = page.getByRole('button', { name: m.session_stop, exact: true });
	await page.route('**/api/v1/sessions/*/stop', (route) => route.abort());
	await stop.click();
	await expect(page.getByText(m.error_unknown)).toBeVisible();
	await expect(stop).toBeEnabled();
	await page.unroute('**/api/v1/sessions/*/stop');
});

test('stop ends the session', async () => {
	await page.goto('/import');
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
	for (const [path, title] of [
		['/import', m.import_title],
		['/import/check', m.check_title],
		['/import/upload', m.upload_title]
	]) {
		await page.goto(path);
		await expect(page.getByRole('heading', { name: title })).toBeVisible();
		const width = await page.evaluate(() => document.documentElement.scrollWidth);
		expect(width, path).toBeLessThanOrEqual(360);
	}
});

const files = (pair: Locator) => pair.locator('figcaption');

test('keyboard only: fix a load until the session is closed', async () => {
	await page.setViewportSize(DESKTOP);
	await upload(page, 'Keys', m.import_mode_scan_order, threeScans());
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_checking);
	const sessionUrl = page.url();

	await page.goto('/import/check');
	await expect(page.getByRole('heading', { name: m.check_title })).toBeVisible();
	await expect(page.getByText(m.check_shortcuts, { exact: true })).toBeVisible();
	const session = page.getByRole('region', { name: 'Keys', exact: true });
	const pairs = session.getByTestId('pair');
	const waiting = session.getByTestId('waiting-back');
	await expect(session.getByText(m.warning_odd_count)).toBeVisible();
	await expect(pairs).toHaveCount(1);
	await expect(waiting).toHaveCount(1);
	await expect(pairs.first()).toHaveAttribute('tabindex', '0');

	// A discard can be called off with Escape, focus comes back to the photo.
	await pairs.first().focus();
	await page.keyboard.press('d');
	const discard = page.getByRole('dialog', { name: m.check_discard_title });
	await expect(discard).toBeVisible();
	await page.keyboard.press('Escape');
	await expect(discard).toHaveCount(0);
	await expect(pairs.first()).toBeFocused();
	await expect(pairs).toHaveCount(1);

	await page.keyboard.press('n');
	await expect(waiting).toHaveCount(2);
	await expect(files(pairs.first()).nth(1)).toHaveText('');
	await expect(pairs.first()).toBeFocused();

	await page.keyboard.press('a');
	const attach = page.getByRole('dialog', { name: m.check_attach_title });
	await expect(attach.getByRole('button').first()).toBeFocused(); // scan2, the second is scan3
	await page.keyboard.press('Tab');
	await page.keyboard.press('Enter');
	await expect(waiting).toHaveCount(1);
	await expect(files(pairs.first()).nth(1)).toHaveText('scan3.png');
	await expect(pairs.first()).toBeFocused();

	await page.keyboard.press('s');
	await expect(files(pairs.first()).first()).toHaveText('scan3.png');
	await expect(files(pairs.first()).nth(1)).toHaveText('scan1.jpg');

	await page.keyboard.press('h');
	await expect(files(pairs.first()).first()).not.toHaveText('scan3.png');
	await expect(waiting).toHaveCount(1);

	await waiting.first().focus();
	await page.keyboard.press('d');
	await expect(discard).toBeVisible();
	await expect(discard.getByRole('button', { name: m.check_cancel })).toBeFocused();
	await page.keyboard.press('Tab');
	await page.keyboard.press('Enter');
	await expect(waiting).toHaveCount(0);
	// the warnings about the swapped photos are false alarms
	await expect(pairs.first()).toBeFocused();
	await page.keyboard.press('c');
	await expect(session).toHaveCount(0);
	await expect(page.getByText(m.check_empty)).toBeVisible();

	await page.goto(sessionUrl);
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_closed);
});

test('keyboard only: looks right closes a session with a blank front', async () => {
	await upload(page, 'Blank', m.import_mode_fronts_only, [
		scan('front-0.jpg', 'scan1.jpg'),
		scan('blank_back-0.jpg', 'blank.jpg')
	]);
	await page.goto('/import/check');
	const session = page.getByRole('region', { name: 'Blank', exact: true });
	await expect(session.getByText(m.warning_blank_front)).toBeVisible();
	await expect(session.getByTestId('pair')).toHaveCount(2);

	await session.getByTestId('pair').last().focus();
	await page.keyboard.press('ArrowLeft');
	await expect(session.getByTestId('pair').first()).toBeFocused();
	await page.keyboard.press('j');
	await expect(session.getByTestId('pair').last()).toBeFocused();
	await page.keyboard.press('c');
	await expect(session).toHaveCount(0);
	await expect(page.getByText(m.check_empty)).toBeVisible();
});

test('phone: fix a load with taps', async () => {
	await page.setViewportSize(PHONE);
	await upload(page, 'Taps', m.import_mode_scan_order, threeScans());
	await page.goto('/import/check');
	const session = page.getByRole('region', { name: 'Taps', exact: true });
	const pairs = session.getByTestId('pair');
	const waiting = session.getByTestId('waiting-back');
	await expect(pairs).toHaveCount(1);
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);

	for (const button of await session.getByRole('button').all()) {
		const box = await button.boundingBox();
		expect(box?.height).toBeGreaterThanOrEqual(44);
	}

	// a stale view is answered with a message and a reload
	await page.route('**/api/v1/pairs/swap', (route) =>
		route.fulfill({ status: 409, json: { detail: 'version_conflict' } })
	);
	await pairs.first().getByRole('button', { name: m.check_swap }).click();
	await expect(page.getByText(m.error_version_conflict)).toBeVisible();
	await page.unroute('**/api/v1/pairs/swap');
	await expect(pairs).toHaveCount(1);

	await pairs.first().getByRole('button', { name: m.check_no_back }).click();
	await expect(waiting).toHaveCount(2);
	await pairs.first().getByRole('button', { name: m.check_attach }).click();
	await page
		.getByRole('dialog', { name: m.check_attach_title })
		.getByRole('button', { name: /scan3\.png/ })
		.click();
	await expect(files(pairs.first()).nth(1)).toHaveText('scan3.png');
	await pairs.first().getByRole('button', { name: m.check_swap }).click();
	await expect(files(pairs.first()).first()).toHaveText('scan3.png');
	await pairs.first().getByRole('button', { name: m.check_shift }).click();
	await expect(files(pairs.first()).first()).not.toHaveText('scan3.png');

	await waiting.first().getByRole('button', { name: m.check_discard }).click();
	await page
		.getByRole('dialog', { name: m.check_discard_title })
		.getByRole('button', { name: m.check_discard, exact: true })
		.click();
	await expect(waiting).toHaveCount(0);
	await session.getByRole('button', { name: m.check_looks_right }).click();
	await expect(session).toHaveCount(0);
	await expect(page.getByText(m.check_empty)).toBeVisible();
});

test('a failed request leaves the page usable', async () => {
	await page.setViewportSize(DESKTOP);
	await upload(page, 'Net', m.import_mode_scan_order, threeScans());
	await page.goto('/import/check');
	const session = page.getByRole('region', { name: 'Net', exact: true });
	const pair = session.getByTestId('pair').first();
	const swap = pair.getByRole('button', { name: m.check_swap });

	await page.route('**/api/v1/pairs/no-back', (route) => route.abort());
	await pair.getByRole('button', { name: m.check_no_back }).click();
	await expect(page.getByText(m.error_unknown)).toBeVisible();
	await expect(swap).toBeEnabled();
	await expect(files(pair).nth(1)).toHaveText('scan2.jpg');
	await page.unroute('**/api/v1/pairs/no-back');
	await pair.getByRole('button', { name: m.check_no_back }).click();
	await expect(files(pair).nth(1)).toHaveText('');

	await page.route('**/api/v1/photos/*/back', (route) => route.abort());
	await pair.locator('input[type=file]').setInputFiles(scan('back-1.png', 'again.png'));
	await expect(page.getByText(m.error_unknown)).toBeVisible();
	await expect(pair.getByRole('button', { name: m.back_add })).toBeEnabled();
	await page.unroute('**/api/v1/photos/*/back');

	// the focus stays on the photo after a back was added
	await pair.locator('input[type=file]').setInputFiles(scan('back-1.png', 'again.png'));
	await expect(files(pair).nth(1)).toHaveText('again.png');
	await expect(pair).toBeFocused();

	await page.route('**/api/v1/uploads', (route) => route.abort());
	await page.goto('/import/upload');
	await page.getByLabel(m.import_album_name, { exact: true }).fill('Net 2');
	await page.locator('input[type=file]').setInputFiles(threeScans());
	await page.getByRole('button', { name: m.upload_submit }).click();
	await expect(page.getByRole('alert').filter({ hasText: m.error_unknown })).toBeVisible();
	await expect(page.getByRole('button', { name: m.upload_submit })).toBeEnabled();
	await page.unroute('**/api/v1/uploads');
});

test('files without a session wait in the import check', async () => {
	await page.setViewportSize(DESKTOP);
	const side = {
		id: '00000000-0000-4000-8000-000000000009',
		file_name: 'loose.jpg',
		is_blank: false,
		looks_like_photo: false,
		page_index: 2,
		preview_400: null,
		preview_2048: null
	};
	const FILE = '00000000-0000-4000-8000-0000000000f1';
	const OTHER = '00000000-0000-4000-8000-0000000000f2';
	let confirmed: unknown = null;
	await page.route('**/api/v1/import/check', (route) =>
		route.fulfill({
			json: {
				sessions: [],
				unsessioned: confirmed
					? { waiting_backs: [], warnings: [] }
					: {
							waiting_backs: [side],
							warnings: [
								{ code: 'odd_pages', side_id: side.id, file_id: OTHER },
								{ code: 'blank_front', side_id: null, file_id: FILE }
							]
						}
			}
		})
	);
	await page.route('**/api/v1/loads/confirm', (route) => {
		confirmed = route.request().postDataJSON();
		return route.fulfill({
			json: { sessions: [], unsessioned: { waiting_backs: [], warnings: [] } }
		});
	});
	await page.goto('/import/check');
	const loose = page.getByRole('region', { name: m.check_unsessioned, exact: true });
	await expect(loose.getByText(m.warning_odd_pages)).toBeVisible();
	await expect(loose.getByTestId('waiting-back')).toHaveCount(1);
	// an odd page is not a false alarm, only the blank front can be confirmed
	const looksRight = loose.getByRole('button', { name: m.check_looks_right });
	await expect(looksRight).toHaveCount(1);
	await looksRight.click();
	await expect.poll(() => confirmed).toEqual({ file_id: FILE });
	await expect(loose).toHaveCount(0);
	await expect(page.getByText(m.check_empty)).toBeVisible();
	await page.unroute('**/api/v1/loads/confirm');
	await page.unroute('**/api/v1/import/check');
});

test('upload into an existing album and add a back', async () => {
	await page.setViewportSize(DESKTOP);
	await upload(
		page,
		ALBUM,
		m.import_mode_fronts_only,
		[scan('front-0.jpg', 'one.jpg'), scan('front-1.png', 'two.png')],
		true
	);
	await expect(page.getByRole('heading', { name: ALBUM })).toBeVisible();
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_closed);
	await expect(page.getByTestId('photo-count')).toHaveText('2');

	const input = page.locator('input[type=file]').first();
	await expect(input).toHaveAttribute('capture', 'environment');
	await expect(input).toHaveAttribute('accept', 'image/*,application/pdf');
	const pair = page.getByTestId('pair').first();
	await input.setInputFiles(scan('back-0.jpg', 'back-a.jpg'));
	await expect(files(pair).nth(1)).toHaveText('back-a.jpg');

	await input.setInputFiles(scan('back-1.png', 'back-b.png'));
	await expect(files(pair).nth(1)).toHaveText('back-b.png');
	// the replaced back is not lost, it waits
	await expect(page.getByText('back-a.jpg')).toHaveCount(1);
	await expect(page.getByRole('heading', { name: m.session_waiting_backs })).toBeVisible();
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
