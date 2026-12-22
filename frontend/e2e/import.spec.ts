import { readFileSync } from 'node:fs';
import { extname, join } from 'node:path';
import { expect, test, type Locator, type Page, type Request } from '@playwright/test';
import { expectAccessible } from './library';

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
// Uploads and added backs are imported before the request answers, which takes seconds per file
// when the machine is busy.
test.setTimeout(90_000);
const BACK_ADDED = { timeout: 20_000 };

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
	// the request imports every file before it answers, which takes long when the machine is busy
	await expect(p).toHaveURL(/\/import\/sessions\/[0-9a-f-]+$/, { timeout: 60_000 });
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
	await expect(username.or(page.getByRole('heading', { name: m.photos_title }))).toBeVisible();
	if (await username.isVisible()) {
		await username.fill('admin');
		await page.getByLabel(m.field_password, { exact: true }).fill(PASSWORD);
		await page.getByRole('button', { name: m.login_submit }).click();
	}
	await expect(page.getByRole('heading', { name: m.photos_title })).toBeVisible();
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

	await expect(page.getByText(warningLine(m.warning_blank_front, ['scan3.jpg']))).toBeVisible();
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
		for (const select of await page.getByRole('combobox').all()) {
			expect((await select.boundingBox())?.height, path).toBeGreaterThanOrEqual(44);
		}
		await expect(page.getByRole('tablist', { name: m.import_tabs })).toBeVisible();
		for (const tab of await page.getByRole('tab').all()) {
			expect((await tab.boundingBox())?.height, path).toBeGreaterThanOrEqual(44);
		}
	}

	// the help fits the screen
	await page.goto('/import/check');
	await page.getByTestId('show-keys').click();
	const help = page.getByTestId('key-help');
	await expect(help).toBeVisible();
	const box = (await help.boundingBox())!;
	expect(box.x).toBeGreaterThanOrEqual(0);
	expect(box.x + box.width).toBeLessThanOrEqual(360);
	await page.keyboard.press('Escape');
});

// real dragleave events carry the pointer position
const INSIDE = { clientX: 300, clientY: 300 };

const files = (pair: Locator) => pair.locator('figcaption');

// A warning with the files it is about: three names at most, then "+N".
const warningLine = (warning: string, names: string[]) =>
	m.warning_files
		.replace('{warning}', warning)
		.replace(
			'{files}',
			names.length > 3
				? `${names.slice(0, 3).join(', ')} ${m.warning_more.replace('{count}', String(names.length - 3))}`
				: names.join(', ')
		);

// eslint-disable-next-line no-empty-pattern -- Playwright wants a destructured first argument
test('keyboard only: fix a load until the session is closed', async ({}, testInfo) => {
	await page.setViewportSize(DESKTOP);
	await upload(page, 'Keys', m.import_mode_scan_order, threeScans());
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_checking);
	const sessionUrl = page.url();

	await page.goto('/import/check');
	await expect(page.getByRole('heading', { name: m.check_title })).toBeVisible();
	await expect(page.getByRole('button', { name: m.keys_show })).toBeVisible();
	const session = page.getByRole('region', { name: 'Keys', exact: true });
	const pairs = session.getByTestId('pair');
	const waiting = session.getByTestId('waiting-back');
	await expect(session.getByText(m.warning_odd_count)).toBeVisible();
	await expect(pairs).toHaveCount(1);
	await expect(waiting).toHaveCount(1);
	await expect(pairs.first()).toHaveAttribute('tabindex', '0');
	await expectAccessible(page, testInfo, 'import check with a pair and a waiting back');

	// A discard can be called off with Escape, focus comes back to the photo.
	await pairs.first().focus();
	await page.keyboard.press('d');
	const discard = page.getByRole('dialog', { name: m.check_discard_title });
	await expect(discard).toBeVisible();
	await expectAccessible(page, testInfo, 'discard dialog');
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
	await expectAccessible(page, testInfo, 'attach dialog');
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

test('the import pages are tabs, Check shows how many to review', async () => {
	await page.setViewportSize(DESKTOP);
	// one pair and a leftover image
	await upload(page, 'Tabs', m.import_mode_scan_order, threeScans());
	const tabs = page.getByRole('tablist', { name: m.import_tabs });
	const scanTab = tabs.getByRole('tab', { name: m.import_tab_scan });
	const check = tabs.getByRole('tab', { name: m.import_tab_check });
	// a session is opened from the scan tab
	await expect(scanTab).toHaveAttribute('aria-selected', 'true');
	const reviewCount = async () => {
		const body = (await (await page.request.get('/api/v1/import/check')).json()) as {
			sessions: { loads: { pairs: unknown[]; waiting_backs: unknown[] }[] }[];
			unsessioned: { waiting_backs: unknown[] };
		};
		return (
			body.unsessioned.waiting_backs.length +
			body.sessions.reduce(
				(sum, session) =>
					sum +
					session.loads.reduce((n, load) => n + load.pairs.length + load.waiting_backs.length, 0),
				0
			)
		);
	};
	expect(await reviewCount()).toBe(2);
	await expect(check).toContainText('2');
	await expect(check).toContainText(m.import_check_open.replace('{count}', '2'));

	await page.goto('/import');
	await expect(scanTab).toHaveAttribute('aria-selected', 'true');
	await scanTab.focus();
	await page.keyboard.press('ArrowRight');
	await page.keyboard.press('Enter');
	await expect(page).toHaveURL(/\/import\/upload$/);
	await expect(tabs.getByRole('tab', { name: m.import_tab_upload })).toHaveAttribute(
		'aria-selected',
		'true'
	);
	// the focus stays on the tabs after a navigation made from them
	await expect(tabs.getByRole('tab', { name: m.import_tab_upload })).toBeFocused();
	await page.keyboard.press('ArrowRight');
	await page.keyboard.press('Enter');
	await expect(page).toHaveURL(/\/import\/check$/);

	// the number follows what is done on the check page, without a reload: with the leftover image
	// gone the load is clean, the session closes and nothing is left to check
	const session = page.getByRole('region', { name: 'Tabs', exact: true });
	await session.getByTestId('waiting-back').getByRole('button', { name: m.check_discard }).click();
	await page
		.getByRole('dialog', { name: m.check_discard_title })
		.getByRole('button', { name: m.check_discard })
		.click();
	await expect(check).toHaveText(m.import_tab_check);
	expect(await reviewCount()).toBe(0);
});

test('the check page help opens with ? and the button, and closes with ?', async () => {
	await page.goto('/import/check');
	await expect(page.getByRole('heading', { name: m.check_title })).toBeVisible();
	await page.keyboard.press('?');
	const help = page.getByTestId('key-help');
	await expect(help).toContainText(m.check_key_select);
	await page.keyboard.press('?');
	await expect(help).toHaveCount(0);
	await page.getByRole('button', { name: m.keys_show }).click();
	await expect(help).toBeVisible();
	await page.keyboard.press('Escape');
	await expect(help).toHaveCount(0);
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
	await expect(files(pair).nth(1)).toHaveText('again.png', BACK_ADDED);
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
	// no `capture`: the phone's picker then also offers files, not only the camera
	await expect(input).not.toHaveAttribute('capture');
	await expect(input).toHaveAttribute('accept', 'image/*,application/pdf');
	const pair = page.getByTestId('pair').first();
	await input.setInputFiles(scan('back-0.jpg', 'back-a.jpg'));
	await expect(files(pair).nth(1)).toHaveText('back-a.jpg', BACK_ADDED);

	await input.setInputFiles(scan('back-1.png', 'back-b.png'));
	await expect(files(pair).nth(1)).toHaveText('back-b.png', BACK_ADDED);
	// the replaced back is not lost, it waits
	await expect(page.getByText('back-a.jpg', { exact: true })).toHaveCount(1);
	await expect(page.getByRole('heading', { name: m.session_waiting_backs })).toBeVisible();
});

// Three pairs and a leftover image in scan order, which raises a warning.
const sevenScans = () => [
	scan('front-0.jpg', 's1.jpg'),
	scan('back-0.jpg', 's2.jpg'),
	scan('front-1.png', 's3.png'),
	scan('back-1.png', 's4.png'),
	scan('front-2.tif', 's5.tif'),
	scan('back-2.tif', 's6.tif'),
	scan('crooked-0.jpg', 's7.jpg')
];

// Single-page files, as a scanner writing one file per side produces them.
const singles = () => [
	scan('front-0.jpg', 's1.jpg'),
	scan('back-0.jpg', 's2.jpg'),
	scan('front-1.png', 's3.png'),
	scan('back-1.png', 's4.png')
];

// Names of the controls of one load.
const ctl = (number: number) => ({
	selectAll: m.select_all_load.replace('{number}', String(number)),
	discardAll: m.discard_all_load.replace('{number}', String(number))
});
const scanOrderTitle = () => m.mode_switch_title.replace('{mode}', m.import_mode_scan_order);
const checkbox = (scope: Locator | Page, file: string) =>
	scope.getByLabel(m.select_file.replace('{file}', file), { exact: true });
const bar = () => page.getByRole('region', { name: m.select_bar });
const selected = (count: number) =>
	page.getByRole('status').filter({ hasText: m.select_count.replace('{count}', String(count)) });
const counts = (text: string, photos: number, backs: number) =>
	text.replace('{photos}', String(photos)).replace('{backs}', String(backs));

async function dragFiles(target: Locator, type: string, ...dropped: ReturnType<typeof scan>[]) {
	const dataTransfer = await target.page().evaluateHandle(
		(list) => {
			const data = new DataTransfer();
			for (const file of list) {
				const bytes = Uint8Array.from(atob(file.base64), (c) => c.charCodeAt(0));
				data.items.add(new File([bytes], file.name, { type: file.mimeType }));
			}
			return data;
		},
		dropped.map((file) => ({
			name: file.name,
			mimeType: file.mimeType,
			base64: file.buffer.toString('base64')
		}))
	);
	await target.dispatchEvent(type, { dataTransfer });
}

test('bulk: select with x and a shift range, keyboard only', async () => {
	await page.setViewportSize(DESKTOP);
	await upload(page, 'Select', m.import_mode_scan_order, sevenScans());
	await page.goto('/import/check');
	const session = page.getByRole('region', { name: 'Select', exact: true });
	const pairs = session.getByTestId('pair');
	await expect(pairs).toHaveCount(3);
	await expect(session.getByTestId('waiting-back')).toHaveCount(1);
	await expect(bar()).toHaveCount(0);

	await pairs.nth(0).focus();
	await page.keyboard.press('x');
	await expect(checkbox(session, 's1.jpg')).toBeChecked();
	await expect(selected(1)).toHaveCount(1);

	await checkbox(session, 's5.tif').focus();
	await page.keyboard.press('Shift+Space');
	await expect(selected(3)).toHaveCount(1);
	await expect(checkbox(session, 's3.png')).toBeChecked();

	await pairs.nth(1).focus();
	await page.keyboard.press('x');
	await expect(checkbox(session, 's3.png')).not.toBeChecked();
	await expect(selected(2)).toHaveCount(1);

	await bar().getByRole('button', { name: m.select_clear }).click();
	await expect(bar()).toHaveCount(0);
	await expect(session.getByRole('checkbox', { checked: true })).toHaveCount(0);
});

test('bulk: a conflict reloads and clears the selection', async () => {
	await page.goto('/import/check');
	const session = page.getByRole('region', { name: 'Select', exact: true });
	const pairs = session.getByTestId('pair');
	await expect(pairs).toHaveCount(3);
	await page.route('**/api/v1/pairs/bulk', (route) =>
		route.fulfill({ status: 409, json: { detail: 'version_conflict' } })
	);
	await checkbox(session, 's1.jpg').check();
	await checkbox(session, 's3.png').check();
	await bar().getByRole('button', { name: m.check_discard, exact: true }).click();
	await page
		.getByRole('dialog', { name: m.discard_selected_title })
		.getByRole('button', { name: m.check_discard, exact: true })
		.click();
	await expect(page.getByText(m.error_version_conflict)).toBeVisible();
	await expect(bar()).toHaveCount(0);
	await expect(checkbox(session, 's1.jpg')).not.toBeChecked();
	await expect(pairs).toHaveCount(3);
	await page.unroute('**/api/v1/pairs/bulk');
});

test('bulk: select all in a load and mark it as looks right', async () => {
	await page.goto('/import/check');
	const session = page.getByRole('region', { name: 'Select', exact: true });
	let body: { action: string; items: Record<string, unknown>[] } | null = null;
	await page.route('**/api/v1/pairs/bulk', async (route) => {
		body = route.request().postDataJSON() as typeof body;
		await route.continue();
	});
	await session.getByLabel(ctl(1).selectAll, { exact: true }).check();
	await expect(selected(4)).toHaveCount(1);
	await bar().getByRole('button', { name: m.bulk_not_blank }).click();
	await expect.poll(() => body?.action).toBe('looks_right');
	const items = body!.items;
	expect(items).toHaveLength(4);
	expect(items.filter((i) => 'photo_id' in i && typeof i.version === 'number')).toHaveLength(3);
	expect(items.filter((i) => 'side_id' in i && !('photo_id' in i))).toHaveLength(1);
	await expect(bar()).toHaveCount(0);
	await expect(page.getByText(new RegExp(m.bulk_done.replace('{count}', '\\d+')))).toBeVisible();
	await expect(session.getByRole('checkbox', { checked: true })).toHaveCount(0);
	await page.unroute('**/api/v1/pairs/bulk');
});

test('bulk: discard two of three pairs', async () => {
	await page.goto('/import/check');
	const session = page.getByRole('region', { name: 'Select', exact: true });
	const pairs = session.getByTestId('pair');
	await expect(pairs).toHaveCount(3);
	await checkbox(session, 's1.jpg').check();
	await checkbox(session, 's3.png').check();
	await bar().getByRole('button', { name: m.check_discard, exact: true }).click();
	const dialog = page.getByRole('dialog', { name: m.discard_selected_title });
	await expect(dialog.getByText(counts(m.discard_many_text, 2, 0))).toBeVisible();
	await dialog.getByRole('button', { name: m.check_discard, exact: true }).click();
	await expect(pairs).toHaveCount(1);
	await expect(files(pairs.first()).first()).toHaveText('s5.tif');
	await expect(session.getByTestId('waiting-back')).toHaveCount(1);
	await expect(bar()).toHaveCount(0);
});

test('bulk: the selection bar is usable on a phone', async () => {
	await page.setViewportSize(PHONE);
	await page.goto('/import/check');
	const session = page.getByRole('region', { name: 'Select', exact: true });
	await checkbox(session, 's5.tif').check();
	await checkbox(session, 's7.jpg').check();
	await expect(bar()).toBeVisible();
	await expect(selected(2)).toHaveCount(1);

	const nav = await page.getByRole('navigation', { name: m.nav_main }).boundingBox();
	const box = await bar().boundingBox();
	expect(box!.y + box!.height).toBeLessThanOrEqual(nav!.y + 1);
	expect(box!.x + box!.width).toBeLessThanOrEqual(360);
	for (const button of await bar().getByRole('button').all()) {
		expect((await button.boundingBox())?.height).toBeGreaterThanOrEqual(44);
	}
	for (const file of ['s5.tif', 's7.jpg']) {
		const label = await checkbox(session, file).locator('xpath=ancestor::label').boundingBox();
		expect(label?.height, file).toBeGreaterThanOrEqual(44);
	}
	expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
	await bar().getByRole('button', { name: m.select_clear }).click();
	await expect(bar()).toHaveCount(0);
});

test('bulk: discard all of a session', async () => {
	await page.setViewportSize(DESKTOP);
	await page.goto('/import/check');
	const session = page.getByRole('region', { name: 'Select', exact: true });
	const sessionUrl = await session
		.getByRole('link', { name: m.session_title })
		.getAttribute('href');
	let body: Record<string, unknown> | null = null;
	await page.route('**/api/v1/loads/discard-all', async (route) => {
		body = route.request().postDataJSON() as typeof body;
		await route.continue();
	});
	await session.getByRole('button', { name: m.discard_all_session, exact: true }).click();
	const dialog = page.getByRole('dialog', { name: m.discard_all_title });
	await expect(dialog.getByText(counts(m.discard_many_text, 1, 1))).toBeVisible();
	await dialog.getByRole('button', { name: m.discard_all, exact: true }).click();
	await expect(session).toHaveCount(0);
	expect(Object.keys(body!)).toEqual(['session_id']);
	await page.unroute('**/api/v1/loads/discard-all');

	await page.goto(sessionUrl!);
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_closed);
	await expect(page.getByTestId('photo-count')).toHaveText('0');
});

test('dropping files on a pair adds the back, elsewhere nothing happens', async () => {
	await upload(page, 'Drops', m.import_mode_fronts_only, [
		scan('front-0.jpg', 'one.jpg'),
		scan('front-1.png', 'two.png'),
		scan('front-2.tif', 'three.tif')
	]);
	await expect(page.getByTestId('photo-count')).toHaveText('3');
	const url = page.url();
	const pair = page.getByTestId('pair').first();
	const target = pair.locator('[data-drop-target]');
	let sent = 0;
	await page.route('**/api/v1/photos/*/back', async (route) => {
		sent += 1;
		await route.continue();
	});

	await dragFiles(target, 'dragenter', scan('back-0.jpg', 'x.jpg'));
	await expect(pair.getByText(m.drop_here)).toBeVisible();
	await target.dispatchEvent('dragleave', INSIDE);
	await expect(pair.getByText(m.drop_here)).toHaveCount(0);

	// entering a child before the card is left (and no relatedTarget, as in Safari) keeps the highlight
	const figure = pair.locator('figure').first();
	await dragFiles(target, 'dragenter', scan('back-0.jpg', 'x.jpg'));
	await dragFiles(figure, 'dragenter', scan('back-0.jpg', 'x.jpg'));
	await target.dispatchEvent('dragleave', INSIDE);
	await expect(pair.getByText(m.drop_here)).toBeVisible();
	await figure.dispatchEvent('dragleave', INSIDE);
	await expect(pair.getByText(m.drop_here)).toHaveCount(0);

	// a drag that ends without matching dragleave events does not leave the highlight stuck
	const windowEvent = (type: string, init: { clientX?: number; clientY?: number }) =>
		page.evaluate(({ t, i }) => window.dispatchEvent(new DragEvent(t, i)), { t: type, i: init });
	for (const [type, init] of [
		['dragend', {}],
		['drop', {}],
		['dragleave', { clientX: -1, clientY: 100 }]
	] as const) {
		await dragFiles(target, 'dragenter', scan('back-0.jpg', 'x.jpg'));
		await dragFiles(figure, 'dragenter', scan('back-0.jpg', 'x.jpg'));
		await target.dispatchEvent('dragleave', INSIDE);
		await expect(pair.getByText(m.drop_here)).toBeVisible();
		await windowEvent(type, init);
		await expect(pair.getByText(m.drop_here), type).toHaveCount(0);
	}
	// a leave inside the window does not end it
	await dragFiles(target, 'dragenter', scan('back-0.jpg', 'x.jpg'));
	await windowEvent('dragleave', { clientX: 300, clientY: 300 });
	await expect(pair.getByText(m.drop_here)).toBeVisible();
	await target.dispatchEvent('dragleave', INSIDE);
	await expect(pair.getByText(m.drop_here)).toHaveCount(0);

	await dragFiles(target, 'drop', scan('back-0.jpg', 'x.jpg'), scan('back-1.png', 'y.png'));
	await expect(page.getByText(m.drop_one_file)).toBeVisible();
	expect(sent).toBe(0);
	await expect(files(pair).nth(1)).toHaveText('');

	await dragFiles(target, 'drop', scan('back-0.jpg', 'dropped.jpg'));
	await expect(files(pair).nth(1)).toHaveText('dropped.jpg', BACK_ADDED);
	expect(sent).toBe(1);
	await page.unroute('**/api/v1/photos/*/back');

	// the browser must not open a file dropped on empty space
	const prevented = await page.evaluate(() => {
		const dropFile = (type: string, data: DataTransfer) => {
			const event = new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: data });
			document.body.dispatchEvent(event);
			return event.defaultPrevented;
		};
		const withFile = new DataTransfer();
		withFile.items.add(new File(['x'], 'x.jpg', { type: 'image/jpeg' }));
		const withText = new DataTransfer();
		withText.setData('text/plain', 'x');
		return [dropFile('dragover', withFile), dropFile('drop', withFile), dropFile('drop', withText)];
	});
	expect(prevented).toEqual([true, true, false]);
	expect(page.url()).toBe(url);
});

test('session view: select photos, discard them and discard all', async () => {
	const pairs = page.getByTestId('pair');
	await expect(pairs).toHaveCount(3);
	await checkbox(page, 'three.tif').check();
	await expect(selected(1)).toHaveCount(1);
	await bar().getByRole('button', { name: m.check_discard, exact: true }).click();
	await page
		.getByRole('dialog', { name: m.discard_selected_title })
		.getByRole('button', { name: m.check_discard, exact: true })
		.click();
	await expect(pairs).toHaveCount(2);
	await expect(page.getByTestId('photo-count')).toHaveText('2');
	await expect(bar()).toHaveCount(0);

	await page.getByRole('button', { name: ctl(1).discardAll, exact: true }).click();
	const dialog = page.getByRole('dialog', { name: m.discard_all_title });
	await expect(dialog.getByText(counts(m.discard_many_text, 2, 0))).toBeVisible();
	await dialog.getByRole('button', { name: m.discard_all, exact: true }).click();
	await expect(pairs).toHaveCount(0);
	await expect(page.getByTestId('photo-count')).toHaveText('0');
});

const ghostPair = (n: number, version = 3) => ({
	photo_id: `00000000-0000-4000-8000-00000000020${n}`,
	version,
	front: {
		id: `00000000-0000-4000-8000-00000000010${n}`,
		file_name: `gone${n}.jpg`,
		is_blank: false,
		looks_like_photo: false,
		page_index: 0,
		preview_400: null,
		preview_2048: null
	},
	back: null
});

// Shows `pairs` in one closed load, whatever the real session holds.
const withLoad = (body: Record<string, unknown>, pairs: ReturnType<typeof ghostPair>[]) => {
	body.loads = [
		{ number: 1, closed: true, confirmed: false, pairs, waiting_backs: [], warnings: [] }
	];
};

test('selected items that vanish on the next poll are dropped from the selection', async () => {
	const pair = ghostPair;
	let vanished = false;
	const sessionUrl = /\/api\/v1\/sessions\/[0-9a-f-]+$/;
	await page.route(sessionUrl, async (route) => {
		const response = await route.fetch();
		const body = (await response.json()) as Record<string, unknown>;
		withLoad(body, vanished ? [pair(1, 4)] : [pair(1), pair(2)]);
		await route.fulfill({ response, json: body });
	});
	let body: { items: Record<string, unknown>[] } | null = null;
	await page.route('**/api/v1/pairs/bulk', async (route) => {
		body = route.request().postDataJSON() as typeof body;
		await route.fulfill({ json: { changed: 1 } });
	});
	await page.goto('/import');
	await page.getByLabel(m.import_album_name, { exact: true }).fill('Prune');
	await page.getByRole('button', { name: m.import_start }).click();
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_active);

	await checkbox(page, 'gone1.jpg').check();
	await checkbox(page, 'gone2.jpg').check();
	await expect(selected(2)).toHaveCount(1);
	vanished = true;
	await expect(selected(1)).toHaveCount(1, { timeout: 8000 });
	await bar().getByRole('button', { name: m.check_discard, exact: true }).click();
	await page
		.getByRole('dialog', { name: m.discard_selected_title })
		.getByRole('button', { name: m.check_discard, exact: true })
		.click();
	// the pair was changed meanwhile: the request carries the version from the last poll
	await expect.poll(() => body?.items).toEqual([{ photo_id: pair(1).photo_id, version: 4 }]);

	await page.getByRole('button', { name: m.session_stop, exact: true }).click();
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_closed, {
		timeout: 20_000
	});
	await page.unrouteAll({ behavior: 'ignoreErrors' });
});

test('session view: a stale poll is ignored and drops wait for a running action', async () => {
	let shown = [ghostPair(1), ghostPair(2)];
	let hold = false;
	let release!: () => void;
	const poll = new Promise<void>((resolve) => (release = resolve));
	let heldResolve!: (request: Request) => void;
	const held = new Promise<Request>((resolve) => (heldResolve = resolve));
	let finish!: () => void;
	const action = new Promise<void>((resolve) => (finish = resolve));
	let sent = 0;
	await page.route(/\/api\/v1\/sessions\/[0-9a-f-]+$/, async (route) => {
		const response = await route.fetch();
		const body = (await response.json()) as Record<string, unknown>;
		withLoad(body, shown);
		if (hold) {
			hold = false;
			heldResolve(route.request());
			await poll;
		}
		await route.fulfill({ response, json: body });
	});
	await page.route('**/api/v1/pairs/bulk', async (route) => {
		await action;
		await route.fulfill({ json: { changed: 1 } });
	});
	await page.route('**/api/v1/photos/*/back', async (route) => {
		sent += 1;
		await route.continue();
	});
	await page.goto('/import');
	await page.getByLabel(m.import_album_name, { exact: true }).fill('Stale');
	await page.getByRole('button', { name: m.import_start }).click();
	const pairs = page.getByTestId('pair');
	await expect(pairs).toHaveCount(2);

	// the discard runs (held), a drop on the other pair is refused
	await checkbox(page, 'gone2.jpg').check();
	await bar().getByRole('button', { name: m.check_discard, exact: true }).click();
	await page
		.getByRole('dialog', { name: m.discard_selected_title })
		.getByRole('button', { name: m.check_discard, exact: true })
		.click();
	await dragFiles(
		pairs.first().locator('[data-drop-target]'),
		'drop',
		scan('back-0.jpg', 'busy.jpg')
	);
	await expect(page.getByText(m.drop_busy)).toBeVisible();
	expect(sent).toBe(0);
	await expect(page.getByRole('button', { name: m.back_add }).first()).toBeDisabled();

	// a poll that read the old state is still on its way when the action ends
	hold = true;
	const stalePoll = await held;
	// waits for exactly that poll, registered before anything else can answer
	const stale = page.waitForResponse((r) => r.request() === stalePoll);
	stale.catch(() => {}); // no unhandled rejection when an assertion below fails first
	shown = [ghostPair(1)];
	finish();
	await expect(pairs).toHaveCount(1);
	release();
	await (await stale).finished();
	// the page has read the old answer within a few frames; it must never show two pairs again
	const most = await page.evaluate(
		() =>
			new Promise<number>((done) => {
				let frames = 20;
				let max = 0;
				const look = () => {
					max = Math.max(max, document.querySelectorAll('[data-testid=pair]').length);
					if (--frames > 0) requestAnimationFrame(look);
					else done(max);
				};
				look();
			})
	);
	expect(most).toBe(1);

	await page.getByRole('button', { name: m.session_stop, exact: true }).click();
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_closed, {
		timeout: 20_000
	});
	await page.unrouteAll({ behavior: 'ignoreErrors' });
});

test('session view: x selects the focused card and focus survives actions', async () => {
	await upload(page, 'Keys view', m.import_mode_fronts_only, [
		scan('front-0.jpg', 'one.jpg'),
		scan('front-1.png', 'two.png'),
		scan('front-2.tif', 'three.tif')
	]);
	await expect(page.getByTestId('photo-count')).toHaveText('3');
	const card = (file: string) =>
		page.getByRole('group', { name: m.check_pair.replace('{file}', file) });

	await card('one.jpg').focus();
	await page.keyboard.press('x');
	await expect(checkbox(page, 'one.jpg')).toBeChecked();
	await expect(selected(1)).toHaveCount(1);
	// no shortcut while a field has the focus
	await checkbox(page, 'one.jpg').focus();
	await page.keyboard.press('x');
	await expect(checkbox(page, 'one.jpg')).toBeChecked();

	await bar().getByRole('button', { name: m.check_no_back }).click();
	await expect(bar()).toHaveCount(0);
	await expect(card('one.jpg')).toBeFocused();

	await card('one.jpg').focus();
	await page.keyboard.press('x');
	await bar().getByRole('button', { name: m.check_discard, exact: true }).click();
	await page
		.getByRole('dialog', { name: m.discard_selected_title })
		.getByRole('button', { name: m.check_discard, exact: true })
		.click();
	await expect(page.getByTestId('photo-count')).toHaveText('2');
	await expect(card('three.tif')).toBeFocused(); // pairs are listed by file name

	await page.getByRole('button', { name: m.discard_all_session, exact: true }).click();
	await page
		.getByRole('dialog', { name: m.discard_all_title })
		.getByRole('button', { name: m.discard_all, exact: true })
		.click();
	await expect(page.getByTestId('photo-count')).toHaveText('0');
	await expect(page.getByRole('heading', { name: 'Keys view', level: 1 })).toBeFocused();
});

test('bulk: the sticky bar never covers the focused checkbox on a phone', async () => {
	await page.setViewportSize(PHONE);
	await upload(page, 'Padding', m.import_mode_scan_order, sevenScans());
	await page.goto('/import/check');
	const session = page.getByRole('region', { name: 'Padding', exact: true });
	await expect(session.getByTestId('pair')).toHaveCount(3);
	await checkbox(session, 's1.jpg').check();
	await expect(bar()).toBeVisible();
	// the checkbox is on screen, but under the bar
	const last = checkbox(session, 's7.jpg');
	await last.evaluate((el) =>
		window.scrollTo(0, window.scrollY + el.getBoundingClientRect().top - 600)
	);
	const covered = await bar().boundingBox();
	const before = await last.boundingBox();
	expect(before!.y).toBeGreaterThan(covered!.y);

	await last.focus();
	await expect
		.poll(async () => {
			const box = await last.boundingBox();
			const top = (await bar().boundingBox())?.y ?? 0;
			return box ? box.y + box.height <= top : false;
		})
		.toBe(true);

	await bar().getByRole('button', { name: m.select_clear }).click();
	await page.setViewportSize(DESKTOP);
	await session.getByRole('button', { name: m.discard_all_session, exact: true }).click();
	await page
		.getByRole('dialog', { name: m.discard_all_title })
		.getByRole('button', { name: m.discard_all, exact: true })
		.click();
	await expect(session).toHaveCount(0);
});

test('bulk: more than 1000 selected images show a note and send nothing', async () => {
	await page.setViewportSize(DESKTOP);
	const sides = Array.from({ length: 1001 }, (_, n) => ({
		id: crypto.randomUUID(),
		file_name: `many${n}.jpg`,
		is_blank: false,
		looks_like_photo: false,
		page_index: 0,
		preview_400: null,
		preview_2048: null
	}));
	let sent = 0;
	await page.route('**/api/v1/import/check', (route) =>
		route.fulfill({ json: { sessions: [], unsessioned: { waiting_backs: sides, warnings: [] } } })
	);
	await page.route('**/api/v1/pairs/bulk', (route) => {
		sent += 1;
		return route.fulfill({ json: { changed: 0 } });
	});
	await page.goto('/import/check');
	await page.getByLabel(m.select_all, { exact: true }).check();
	await expect(selected(1001)).toHaveCount(1);
	await expect(bar().getByText(m.select_too_many)).toBeVisible();
	for (const name of [m.check_discard, m.check_no_back, m.bulk_not_blank]) {
		await expect(bar().getByRole('button', { name, exact: true })).toBeDisabled();
	}
	await expect(bar().getByRole('button', { name: m.select_clear })).toBeEnabled();
	await checkbox(page, 'many0.jpg').uncheck();
	await expect(selected(1000)).toHaveCount(1);
	await expect(bar().getByText(m.select_too_many)).toHaveCount(0);
	await expect(bar().getByRole('button', { name: m.bulk_not_blank })).toBeEnabled();
	expect(sent).toBe(0);
	await page.unroute('**/api/v1/import/check');
	await page.unroute('**/api/v1/pairs/bulk');
});

test('dropping a file on a pair works in the import check', async () => {
	await upload(page, 'Dropcheck', m.import_mode_scan_order, threeScans());
	await page.goto('/import/check');
	const session = page.getByRole('region', { name: 'Dropcheck', exact: true });
	const pair = session.getByTestId('pair').first();
	await dragFiles(pair.locator('[data-drop-target]'), 'drop', scan('back-1.png', 'new.png'));
	await expect(files(pair).nth(1)).toHaveText('new.png', BACK_ADDED);
	await expect(pair).toBeFocused();

	// a drop while an action runs is refused
	let release!: () => void;
	const gate = new Promise<void>((resolve) => (release = resolve));
	let sent = 0;
	await page.route('**/api/v1/pairs/swap', async (route) => {
		await gate;
		await route.continue();
	});
	await page.route('**/api/v1/photos/*/back', async (route) => {
		sent += 1;
		await route.continue();
	});
	await pair.getByRole('button', { name: m.check_swap }).click();
	await dragFiles(pair.locator('[data-drop-target]'), 'drop', scan('back-0.jpg', 'late.jpg'));
	await expect(page.getByText(m.drop_busy)).toBeVisible();
	expect(sent).toBe(0);
	release();
	await expect(pair.getByRole('button', { name: m.check_swap })).toBeEnabled();
	await page.unroute('**/api/v1/pairs/swap');
	await page.unroute('**/api/v1/photos/*/back');

	await session.getByRole('button', { name: m.discard_all_session, exact: true }).click();
	await page
		.getByRole('dialog', { name: m.discard_all_title })
		.getByRole('button', { name: m.discard_all, exact: true })
		.click();
	await expect(session).toHaveCount(0);
});

test('the selection action says when there is nothing to clear', async () => {
	await upload(page, 'Odd only', m.import_mode_two_page, [
		scan('back-0.jpg', 'o1.jpg'),
		scan('back-1.png', 'o2.png'),
		scan('back-2.tif', 'o3.tif')
	]);
	await page.goto('/import/check');
	const session = page.getByRole('region', { name: 'Odd only', exact: true });
	await expect(session.getByText(m.warning_odd_pages)).toBeVisible();
	// the bar action only clears blank / photo flags, odd pages are not its business
	await session.getByLabel(ctl(1).selectAll, { exact: true }).check();
	await bar().getByRole('button', { name: m.bulk_not_blank }).click();
	await expect(page.getByText(m.bulk_nothing)).toBeVisible();
	await expect(bar()).toHaveCount(0);
	await expect(session.getByText(m.warning_odd_pages)).toBeVisible();

	await session.getByRole('button', { name: m.discard_all_session, exact: true }).click();
	await page
		.getByRole('dialog', { name: m.discard_all_title })
		.getByRole('button', { name: m.discard_all, exact: true })
		.click();
	await expect(session).toHaveCount(0);
});

test('a wrong pairing mode shows a hint and is switched in the import check', async () => {
	await upload(page, 'Wrong mode', m.import_mode_two_page, singles());
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_checking);
	await expect(page.getByText(m.mode_hint, { exact: true })).toBeVisible();
	const sessionUrl = page.url();

	await page.goto('/import/check');
	const session = page.getByRole('region', { name: 'Wrong mode', exact: true });
	await expect(session.getByText(m.mode_hint)).toBeVisible();
	await expect(session.getByTestId('pair')).toHaveCount(4);
	// four files with the same warning make one line
	await expect(session.getByRole('listitem').filter({ hasText: m.warning_odd_pages })).toHaveCount(
		1
	);
	await expect(
		session.getByText(warningLine(m.warning_odd_pages, ['s1.jpg', 's2.jpg', 's3.png', 's4.png']))
	).toBeVisible();
	await session.getByLabel(m.import_mode, { exact: true }).click();
	await page.getByRole('option', { name: m.import_mode_scan_order, exact: true }).click();
	await session.getByRole('button', { name: m.mode_switch, exact: true }).click();
	const dialog = page.getByRole('dialog', { name: scanOrderTitle() });
	await expect(dialog.getByText(m.mode_switch_reset)).toBeVisible();
	await dialog.getByRole('button', { name: m.mode_switch, exact: true }).click();
	await expect(session).toHaveCount(0);

	await page.goto(sessionUrl);
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_closed);
	await expect(page.getByTestId('photo-count')).toHaveText('2');
	await expect(page.getByText(m.mode_hint, { exact: true })).toHaveCount(0);
});

test('the hint switches the mode from the session view', async () => {
	await upload(page, 'Wrong mode 2', m.import_mode_two_page, singles());
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_checking);
	await page.getByRole('button', { name: m.mode_use_scan_order, exact: true }).click();
	await page
		.getByRole('dialog', { name: scanOrderTitle() })
		.getByRole('button', { name: m.mode_switch, exact: true })
		.click();
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_closed);
	await expect(page.getByText(m.mode_hint, { exact: true })).toHaveCount(0);
});

test('the hint asks to stop first while listening', async () => {
	await page.route(/\/api\/v1\/sessions\/[0-9a-f-]+$/, async (route) => {
		const response = await route.fetch();
		const body = (await response.json()) as Record<string, unknown>;
		body.mode_hint = 'single_page_files';
		await route.fulfill({ response, json: body });
	});
	await page.goto('/import');
	await page.getByLabel(m.import_album_name, { exact: true }).fill('Listening hint');
	await page.getByRole('button', { name: m.import_start }).click();
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_active);
	await expect(page.getByText(m.mode_hint_wait)).toBeVisible();
	// polled hints are announced through the status line
	await expect(page.getByRole('status').filter({ hasText: m.mode_hint })).toHaveCount(1);
	await expect(page.getByRole('button', { name: m.mode_use_scan_order })).toHaveCount(0);
	await page.unroute(/\/api\/v1\/sessions\/[0-9a-f-]+$/);
	await page.getByRole('button', { name: m.session_stop, exact: true }).click();
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_closed, {
		timeout: 20_000
	});
});

test('editors who cannot switch the mode are told who can', async ({ browser }, testInfo) => {
	const { baseURL, locale } = testInfo.project.use;
	await page.request.post('/api/v1/users', {
		headers: { 'X-Umseitig': '1' },
		data: {
			username: 'editor9',
			display_name: 'Editor',
			role: 'editor',
			language: testInfo.project.name,
			password: PASSWORD
		}
	});
	const context = await browser.newContext({ baseURL, locale });
	const editor = await context.newPage();
	const id = '00000000-0000-4000-8000-0000000003ff';
	await editor.route(new RegExp(`/api/v1/sessions/${id}$`), (route) =>
		route.fulfill({
			json: {
				id,
				kind: 'folder',
				state: 'checking',
				pairing_mode: 'two_page',
				expects_envelope: false,
				album: { id, name: 'Not mine' },
				owner: { id: '00000000-0000-4000-8000-0000000003fe', display_name: 'Someone' },
				started_at: new Date().toISOString(),
				stopped_at: null,
				last_file_at: null,
				pending_files: 0,
				failed_files: [],
				envelope: [],
				loads: [],
				folder_error: null,
				mode_hint: 'single_page_files'
			}
		})
	);
	await editor.goto('/login');
	await editor.getByLabel(m.field_username, { exact: true }).fill('editor9');
	await editor.getByLabel(m.field_password, { exact: true }).fill(PASSWORD);
	await editor.getByRole('button', { name: m.login_submit }).click();
	await expect(editor.getByRole('heading', { name: m.photos_title })).toBeVisible();
	await editor.goto(`/import/sessions/${id}`);
	await expect(editor.getByText(m.mode_hint, { exact: true })).toBeVisible();
	await expect(editor.getByText(m.mode_hint_owner)).toBeVisible();
	await expect(editor.getByRole('button', { name: m.mode_use_scan_order })).toHaveCount(0);
	await context.close();
});

test('the start form and the upload page remember the last mode', async () => {
	await page.evaluate(() => localStorage.removeItem('umseitig.pairingMode'));
	await page.goto('/import');
	const mode = page.getByLabel(m.import_mode, { exact: true });
	await expect(mode).toHaveText(m.import_mode_scan_order);
	await pick(page, m.import_mode, m.import_mode_two_page);
	await page.getByLabel(m.import_album_name, { exact: true }).fill('Remember');
	await page.getByRole('button', { name: m.import_start }).click();
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_active);
	await page.getByRole('button', { name: m.session_stop, exact: true }).click();
	await expect(page.getByTestId('session-state')).toHaveText(m.session_state_closed, {
		timeout: 20_000
	});

	await page.goto('/import');
	await expect(mode).toHaveText(m.import_mode_two_page);
	await page.goto('/import/upload');
	await expect(mode).toHaveText(m.import_mode_two_page);
	await upload(page, 'Remember upload', m.import_mode_fronts_only, [scan('front-0.jpg', 'a.jpg')]);
	await page.goto('/import');
	await expect(mode).toHaveText(m.import_mode_fronts_only);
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
	await expect(viewer.getByRole('heading', { name: m.photos_title })).toBeVisible();
	await expect(viewer.getByRole('link', { name: m.nav_import })).toHaveCount(0);
	await viewer.goto('/import');
	await expect(viewer).toHaveURL(/\/$/);
	await context.close();
});

// A session as the API would send it, for pages that must not depend on real data.
const fakeSession = (id: string, extra: Record<string, unknown> = {}) => ({
	id,
	kind: 'folder',
	state: 'closed',
	pairing_mode: 'scan_order',
	expects_envelope: false,
	album: null,
	owner: { id: '00000000-0000-4000-8000-0000000003fe', display_name: 'Someone' },
	started_at: new Date().toISOString(),
	stopped_at: new Date().toISOString(),
	last_file_at: null,
	pending_files: 0,
	failed_files: [],
	envelope: [],
	loads: [],
	folder_error: null,
	mode_hint: null,
	...extra
});

test('a session without an album is titled "No album"', async () => {
	await upload(
		page,
		m.upload_album_none,
		m.import_mode_fronts_only,
		[scan('front-0.jpg', 'n.jpg')],
		true
	);
	await expect(page.getByRole('heading', { level: 1, name: m.upload_album_none })).toBeVisible();
});

test('an album name of only spaces is refused before it is sent', async () => {
	await page.goto('/import');
	const name = page.getByLabel(m.import_album_name, { exact: true });
	await name.fill('   ');
	await page.getByRole('button', { name: m.import_start }).click();
	expect(await name.evaluate((el: HTMLInputElement) => el.validity.patternMismatch)).toBe(true);
	await expect(page).toHaveURL(/\/import$/);
});

test('a session that does not exist is not polled again', async () => {
	let requests = 0;
	await page.route(/\/api\/v1\/sessions\/[0-9a-f-]+$/, (route) => {
		requests += 1;
		return route.fulfill({ status: 404, json: { detail: 'not_found' } });
	});
	await page.goto('/import/sessions/00000000-0000-4000-8000-0000000003fd');
	await expect(page.getByRole('alert').filter({ hasText: m.error_not_found })).toBeVisible();
	await page.waitForTimeout(2600); // longer than a poll interval
	expect(requests).toBe(1);
	// coming back to the tab does not poll either
	await page.evaluate(() => {
		for (const state of ['hidden', 'visible']) {
			Object.defineProperty(document, 'visibilityState', { value: state, configurable: true });
			document.dispatchEvent(new Event('visibilitychange'));
		}
	});
	await page.waitForTimeout(500);
	expect(requests).toBe(1);
	await page.unroute(/\/api\/v1\/sessions\/[0-9a-f-]+$/);
});

test('failures show in the app language, raw backend text only without a code', async () => {
	const id = '00000000-0000-4000-8000-0000000003fc';
	const file = (n: number, name: string, error: string, code: string | null) => ({
		id: `00000000-0000-4000-8000-00000000040${n}`,
		name,
		error,
		code
	});
	await page.route(new RegExp(`/api/v1/sessions/${id}$`), (route) =>
		route.fulfill({
			json: fakeSession(id, {
				failed_files: [
					file(1, 'a.gif', 'file type not supported', 'unsupported_type'),
					file(2, 'b.jpg', 'a brand new reason', 'from_the_future'),
					file(3, 'c.jpg', 'plain old text', null),
					file(4, 'd.jpg', 'OSError: no space left', 'internal_error')
				],
				folder_error: 'folder is not writable',
				folder_error_code: 'not_writable'
			})
		})
	);
	await page.goto(`/import/sessions/${id}`);
	await expect(page.getByText(`a.gif: ${m.failure_unsupported_type}`)).toBeVisible();
	await expect(page.getByText(`b.jpg: ${m.failure_unknown}`)).toBeVisible();
	await expect(page.getByText('c.jpg: plain old text')).toBeVisible();
	await expect(page.getByText(`d.jpg: ${m.failure_internal_error}`)).toBeVisible();
	await expect(page.getByText(m.failure_not_writable)).toBeVisible();
	await expect(page.getByText('file type not supported', { exact: true })).toHaveCount(0);
	await expect(page.getByText('folder is not writable', { exact: true })).toHaveCount(0);
	await page.unroute(new RegExp(`/api/v1/sessions/${id}$`));
});

test('import folder errors on the start page show by their code', async () => {
	await page.route('**/api/v1/import/status', (route) =>
		route.fulfill({
			json: {
				folder_errors: { anna: 'folder is not readable' },
				folder_error_codes: { anna: 'not_readable' }
			}
		})
	);
	await page.goto('/import');
	await expect(page.getByText(`anna: ${m.failure_not_readable}`)).toBeVisible();
	await expect(page.getByText('folder is not readable', { exact: true })).toHaveCount(0);
	await page.unroute('**/api/v1/import/status');
});
