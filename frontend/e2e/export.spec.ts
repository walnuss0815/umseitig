import { chmodSync, existsSync, mkdirSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test, type BrowserContext, type Page } from '@playwright/test';
import {
	HEADERS,
	adminContext,
	importAlbum,
	listPhotos,
	messagesOf,
	userContext,
	type Messages
} from './library';
import { exportDir } from './paths';

test.describe.configure({ mode: 'serial' });

const ALBUM = 'Export trip';
const FOLDER_A = 'e2e-a';
const FOLDER_B = 'e2e-b';

let m: Messages;
let admin: BrowserContext;
let editor: BrowserContext;
let viewer: BrowserContext;
let album: Awaited<ReturnType<typeof importAlbum>>;
// never sent anywhere
let kept: Awaited<ReturnType<typeof importAlbum>>;
let root: string;

const tiles = (p: Page) => p.getByTestId('photo-tile');
const boxes = (p: Page) => p.getByTestId('photo-tile').getByRole('checkbox');
const overflows = (p: Page) =>
	p.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
const say = (text: string, values: Record<string, string | number>) =>
	Object.entries(values).reduce(
		(out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
		text
	);
const folderOf = (subfolder: string) => join(root, subfolder, ALBUM);

async function open(context: BrowserContext, path: string) {
	const page = await context.newPage();
	await page.goto(path);
	return page;
}

// The names of the entries of a ZIP, read from its central directory.
function zipNames(file: Buffer): string[] {
	const end = file.lastIndexOf(Buffer.from([0x50, 0x4b, 0x05, 0x06]));
	const count = file.readUInt16LE(end + 10);
	let at = file.readUInt32LE(end + 16);
	const names: string[] = [];
	for (let n = 0; n < count; n++) {
		const [name, extra, comment] = [28, 30, 32].map((offset) => file.readUInt16LE(at + offset));
		names.push(file.toString('utf8', at + 46, at + 46 + name));
		at += 46 + name + extra + comment;
	}
	return names;
}

async function createTarget(name: string, subfolder: string): Promise<string> {
	const created = await admin.request.post('/api/v1/targets', {
		headers: HEADERS,
		data: { name, type: 'folder', settings: { subfolder } }
	});
	expect(created.status()).toBe(201);
	return ((await created.json()) as { id: string }).id;
}

test.beforeAll(async ({ browser }, testInfo) => {
	test.setTimeout(300_000);
	m = messagesOf(testInfo);
	root = exportDir(new URL(testInfo.project.use.baseURL ?? '').port);
	admin = await adminContext(browser, testInfo);
	editor = await userContext(browser, testInfo, admin, 'exporteditor', 'editor');
	viewer = await userContext(browser, testInfo, admin, 'exportviewer', 'viewer');
	album = await importAlbum(admin.request, testInfo, ALBUM, 3);
	kept = await importAlbum(admin.request, testInfo, 'Stay home', 2);
});

test.afterAll(async () => {
	// a failed test must not leave a folder that the next run cannot clear
	for (const folder of [folderOf(FOLDER_B)]) if (existsSync(folder)) chmodSync(folder, 0o700);
	await Promise.all([admin, editor, viewer].map((context) => context?.close()));
});

test('an admin adds a folder target; the pattern shows an example and rejects mistakes', async () => {
	const page = await open(admin, '/admin/targets');
	await page.getByRole('button', { name: m.targets_create, exact: true }).click();
	const dialog = page.getByRole('dialog', { name: m.targets_create_title });
	await dialog.getByLabel(m.targets_name, { exact: true }).fill('Folder A');
	await dialog.getByLabel(m.targets_subfolder, { exact: true }).fill(FOLDER_A);
	const pattern = dialog.getByLabel(m.targets_pattern, { exact: true });
	const example = dialog.getByTestId('pattern-example');
	const save = dialog.getByRole('button', { name: m.save, exact: true });

	await pattern.fill('{album}.jpg');
	await expect(dialog.getByText(m.targets_pattern_number)).toBeVisible();
	// the message is tied to the field
	const described = await pattern.getAttribute('aria-describedby');
	expect(described).toContain('-error');
	await expect(dialog.locator(`[id="${described?.split(' ').pop()}"]`)).toHaveText(
		m.targets_pattern_number
	);
	await expect(pattern).toHaveAttribute('aria-invalid', 'true');
	await expect(save).toBeDisabled();
	await pattern.fill('{album}-{number}.txt');
	await expect(dialog.getByText(m.targets_pattern_extension)).toBeVisible();
	await pattern.fill('{album}-{number}.jpg');
	await expect(example).toContainText(
		say(m.targets_pattern_example, { example: `${m.targets_example_album}-001.jpg` })
	);
	await pattern.fill('{date}_{number}.jpg');
	await expect(example).toContainText(
		say(m.targets_pattern_example, { example: '1974-06-01_001.jpg' })
	);
	// the subfolder is shown as the server will keep it, and an absolute one is refused
	const subfolder = dialog.getByLabel(m.targets_subfolder, { exact: true });
	await subfolder.fill('a:b/ c ');
	await expect(example).toContainText(
		say(m.targets_path_example, {
			path: `a_b/c/${m.targets_example_album}/1974-06-01_001.jpg`
		})
	);
	await subfolder.fill('/etc');
	await expect(dialog.getByText(m.targets_subfolder_relative)).toBeVisible();
	await expect(save).toBeDisabled();
	await subfolder.fill(FOLDER_A);
	expect(await overflows(page)).toBe(false);

	await save.click();
	await expect(dialog).toHaveCount(0);
	const card = page.getByTestId('target').filter({ hasText: 'Folder A' });
	await expect(card).toHaveCount(1);
	await expect(card).toContainText(m.targets_enabled);
	expect(await overflows(page)).toBe(false);

	// a name is used once
	await page.getByRole('button', { name: m.targets_create, exact: true }).click();
	await dialog.getByLabel(m.targets_name, { exact: true }).fill('folder a');
	await save.click();
	await expect(dialog.getByRole('alert')).toHaveText(m.error_name_taken);
	await page.close();
});

test('parallel exports is kept when a target is edited and can be changed', async () => {
	const page = await open(admin, '/admin/targets');
	const settingsOf = async (name: string) =>
		(
			(await (await admin.request.get('/api/v1/targets')).json()) as {
				name: string;
				settings: { parallel_exports?: number };
			}[]
		).find((target) => target.name === name)?.settings.parallel_exports;
	const edit = async (name: string) => {
		await page.getByRole('button', { name: `${m.targets_edit}: ${name}` }).click();
		return page.getByRole('dialog', { name: m.targets_edit_title });
	};
	expect(await settingsOf('Folder A')).toBe(4);

	// only the name changes: the value stays
	let dialog = await edit('Folder A');
	const parallel = dialog.getByLabel(m.targets_parallel, { exact: true });
	await expect(parallel).toHaveValue('4');
	await dialog.getByLabel(m.targets_name, { exact: true }).fill('Folder A2');
	await dialog.getByRole('button', { name: m.save, exact: true }).click();
	await expect(dialog).toHaveCount(0);
	expect(await settingsOf('Folder A2')).toBe(4);

	// 1 to 8 only; 2 is saved and shown again
	dialog = await edit('Folder A2');
	await parallel.fill('9');
	expect(await parallel.evaluate((input: HTMLInputElement) => input.validity.valid)).toBe(false);
	await parallel.fill('2');
	await dialog.getByLabel(m.targets_name, { exact: true }).fill('Folder A');
	await dialog.getByRole('button', { name: m.save, exact: true }).click();
	await expect(dialog).toHaveCount(0);
	expect(await settingsOf('Folder A')).toBe(2);
	dialog = await edit('Folder A');
	await expect(parallel).toHaveValue('2');
	await parallel.fill('4');
	await dialog.getByRole('button', { name: m.save, exact: true }).click();
	await expect(dialog).toHaveCount(0);
	expect(await settingsOf('Folder A')).toBe(4);
	await page.close();
});

test('an Immich target takes the key write-only and tests the connection', async () => {
	const page = await open(admin, '/admin/targets');
	await page.getByRole('button', { name: m.targets_create, exact: true }).click();
	const dialog = page.getByRole('dialog', { name: m.targets_create_title });
	await dialog.getByLabel(m.targets_name, { exact: true }).fill('Immich A');
	await dialog.getByLabel(m.targets_type, { exact: true }).click();
	await page.getByRole('option', { name: m.targets_type_immich, exact: true }).click();
	const url = dialog.getByLabel(m.targets_url, { exact: true });
	await url.fill('ftp://127.0.0.1');
	expect(await url.evaluate((input: HTMLInputElement) => input.validity.patternMismatch)).toBe(
		true
	);
	await url.fill('http://127.0.0.1:9');
	expect(await url.evaluate((input: HTMLInputElement) => input.validity.valid)).toBe(true);
	const key = dialog.getByLabel(m.targets_key, { exact: true });
	// a password manager must not offer to fill in or save this
	await expect(key).toHaveAttribute('autocomplete', 'new-password');
	await expect(key).toHaveAttribute('data-1p-ignore', 'true');
	await expect(key).toHaveAttribute('data-lpignore', 'true');
	await expect(key).toHaveAttribute('spellcheck', 'false');
	await key.fill('not-a-real-key');
	await dialog.getByRole('button', { name: m.save, exact: true }).click();
	await expect(dialog).toHaveCount(0);
	const card = page.getByTestId('target').filter({ hasText: 'Immich A' });
	await expect(card).toContainText(m.targets_key_saved);
	await expect(card).not.toContainText('not-a-real-key');

	// the key is never sent back: editing shows no key, and the field may stay empty
	await card.getByRole('button', { name: `${m.targets_edit}: Immich A` }).click();
	const edit = page.getByRole('dialog', { name: m.targets_edit_title });
	await expect(edit.getByLabel(m.targets_key, { exact: true })).toHaveValue('');
	await expect(edit.getByLabel(m.targets_key, { exact: true })).not.toHaveAttribute('required', '');
	await edit.getByRole('button', { name: m.cancel, exact: true }).click();
	const listed = await admin.request.get('/api/v1/targets');
	expect(JSON.stringify(await listed.json())).not.toContain('not-a-real-key');

	// nothing listens there: the test says so instead of failing silently
	await card.getByRole('button', { name: `${m.targets_test}: Immich A` }).click();
	await expect(card.getByRole('status')).not.toBeEmpty({ timeout: 30_000 });
	await expect(card.getByRole('status')).not.toHaveText(m.targets_checking, { timeout: 30_000 });

	// a target that was never used is deleted after a confirmation
	await card.getByRole('button', { name: `${m.targets_delete}: Immich A` }).click();
	const confirm = page.getByRole('dialog', {
		name: say(m.targets_delete_title, { name: 'Immich A' })
	});
	await confirm.getByRole('button', { name: m.targets_delete, exact: true }).click();
	await expect(page.getByTestId('target').filter({ hasText: 'Immich A' })).toHaveCount(0);
	await page.close();
});

test('an editor exports the album to the folder and follows the run', async () => {
	test.setTimeout(240_000);
	const page = await open(editor, `/albums/${album.albumId}`);
	await expect(tiles(page)).toHaveCount(3);
	await page.getByLabel(say(m.select_all_loaded, { count: 3 }), { exact: true }).check();
	await page.getByRole('button', { name: m.export_open, exact: true }).click();

	const dialog = page.getByRole('dialog', { name: say(m.export_title, { count: 3 }) });
	await expect(dialog).toContainText(say(m.export_text_album, { album: ALBUM }));
	const preflight = dialog.getByTestId('preflight');
	await expect(preflight).toContainText(say(m.export_pre_photos, { count: 3 }));
	await expect(preflight).toContainText(say(m.export_pre_undated, { count: 3 }));
	await expect(preflight).not.toContainText(say(m.export_pre_already, { count: 3 }));
	expect(await overflows(page)).toBe(false);
	await dialog.getByRole('button', { name: m.export_start, exact: true }).click();
	await expect(dialog.getByTestId('export-started')).toBeVisible();
	await dialog.getByTestId('export-run-link').click();

	await expect(page).toHaveURL(/\/exports\/[0-9a-f-]+$/);
	await expect(page.getByTestId('run-state')).toHaveText(m.export_state_done, { timeout: 180_000 });
	await expect(page.getByTestId('run-counts')).toContainText(
		say(m.export_progress, { done: 3, total: 3 })
	);
	await expect(page.getByTestId('run-counts')).toContainText(`${m.export_item_done}: 3`);
	expect(await overflows(page)).toBe(false);

	// the files are there, whole, and nothing hidden is left over
	const folder = folderOf(FOLDER_A);
	expect(readdirSync(folder).sort()).toEqual([
		'undated_001.jpg',
		'undated_002.jpg',
		'undated_003.jpg'
	]);
	for (const name of readdirSync(folder)) {
		expect(readFileSync(join(folder, name)).subarray(0, 2).toString('hex')).toBe('ffd8');
	}

	// the list shows the run
	await page.goto('/exports');
	const run = page.getByTestId('run').first();
	await expect(run).toContainText('Folder A');
	await expect(run).toHaveAttribute('data-state', 'done');
	expect(await overflows(page)).toBe(false);
	await page.close();
});

test('photos that were sent are not sent again unless asked for', async () => {
	test.setTimeout(240_000);
	const page = await open(editor, `/albums/${album.albumId}`);
	await expect(tiles(page)).toHaveCount(3);
	await page.getByLabel(say(m.select_all_loaded, { count: 3 }), { exact: true }).check();
	await page.getByRole('button', { name: m.export_open, exact: true }).click();
	const dialog = page.getByRole('dialog', { name: say(m.export_title, { count: 3 }) });
	await expect(dialog.getByTestId('preflight')).toContainText(
		say(m.export_pre_already, { count: 3 })
	);
	await expect(dialog.getByText(m.export_all_sent)).toBeVisible();
	const start = dialog.getByRole('button', { name: m.export_start, exact: true });
	await expect(start).toBeDisabled();

	await dialog.getByLabel(m.export_send_anyway, { exact: true }).check();
	await expect(start).toBeEnabled();
	await start.click();
	await dialog.getByTestId('export-run-link').click();
	await expect(page.getByTestId('run-state')).toHaveText(m.export_state_done, { timeout: 180_000 });
	// the same bytes are in the folder already: nothing is written twice
	await expect(page.getByTestId('run-counts')).toContainText(`${m.export_item_already_there}: 3`);
	expect(readdirSync(folderOf(FOLDER_A))).toHaveLength(3);
	await page.close();
});

test('the grid filters by exported or not', async () => {
	const page = await open(editor, '/');
	await expect(tiles(page).first()).toBeVisible();
	await page.getByLabel(m.filter_exported, { exact: true }).click();
	await page.getByRole('option', { name: m.filter_exported_yes, exact: true }).click();
	await expect(page).toHaveURL(/exported=1/);
	await expect(tiles(page)).toHaveCount(3);
	await page.reload();
	await expect(tiles(page)).toHaveCount(3);

	await page.getByLabel(m.filter_exported, { exact: true }).click();
	await page.getByRole('option', { name: m.filter_exported_no, exact: true }).click();
	await expect(page).toHaveURL(/exported=0/);
	await expect(tiles(page).first()).toBeVisible();
	// the grid pages through many photos, so the list of the API says what the filter matches
	const unsent = (await listPhotos(editor.request, '&exported=false')).map((photo) => photo.id);
	for (const id of kept.photoIds) expect(unsent).toContain(id);
	for (const id of album.photoIds) expect(unsent).not.toContain(id);
	await page.close();
});

test('two photos are downloaded as a ZIP, one as a JPEG', async () => {
	const page = await open(editor, `/albums/${album.albumId}`);
	await expect(tiles(page)).toHaveCount(3);
	await boxes(page).nth(0).click();
	await boxes(page).nth(1).click();
	const [zip] = await Promise.all([
		page.waitForEvent('download'),
		page.getByRole('button', { name: m.export_download, exact: true }).click()
	]);
	expect(zip.suggestedFilename()).toMatch(/^umseitig-\d{4}-\d{2}-\d{2}\.zip$/);
	const target = join(root, 'download.zip');
	await zip.saveAs(target);
	expect(statSync(target).size).toBeGreaterThan(0);
	const names = zipNames(readFileSync(target));
	expect(names).toHaveLength(2);
	for (const name of names) expect(name).toMatch(new RegExp(`^${ALBUM}/undated_\\d{3}\\.jpg$`));

	await boxes(page).nth(1).click();
	const [jpeg] = await Promise.all([
		page.waitForEvent('download'),
		page.getByRole('button', { name: m.export_download, exact: true }).click()
	]);
	expect(jpeg.suggestedFilename()).toMatch(/\.jpg$/);
	const saved = join(root, 'download.jpg');
	await jpeg.saveAs(saved);
	expect(readFileSync(saved).subarray(0, 2).toString('hex')).toBe('ffd8');
	await page.close();
});

test('a refused ZIP is told in the app, which stays where it is', async () => {
	const page = await open(editor, `/albums/${album.albumId}`);
	await expect(tiles(page)).toHaveCount(3);
	await page.route('**/api/v1/exports/zip', (route) =>
		route.fulfill({
			status: 503,
			contentType: 'application/json',
			body: JSON.stringify({ detail: 'export_busy' })
		})
	);
	await boxes(page).nth(0).click();
	await boxes(page).nth(1).click();
	await page.getByRole('button', { name: m.export_download, exact: true }).click();
	await expect(page.getByText(m.error_export_busy)).toBeVisible();
	await expect(page).toHaveURL(new RegExp(`/albums/${album.albumId}$`));
	await expect(tiles(page)).toHaveCount(3);
	await page.close();
});

test('the photo page downloads the JPEG next to the original', async () => {
	const page = await open(editor, `/photos/${album.photoIds[0]}`);
	await expect(page.getByTestId('download')).toBeVisible();
	const [jpeg] = await Promise.all([
		page.waitForEvent('download'),
		page.getByTestId('download-jpeg').click()
	]);
	expect(jpeg.suggestedFilename()).toMatch(/\.jpg$/);
	await page.close();
});

test('failed photos are listed with a reason and retried one by one or all', async () => {
	test.setTimeout(300_000);
	const target = await createTarget('Folder B', FOLDER_B);
	const folder = folderOf(FOLDER_B);
	mkdirSync(folder, { recursive: true });
	chmodSync(folder, 0o500); // the server may not write there: every file fails
	try {
		const started = await editor.request.post('/api/v1/exports', {
			headers: HEADERS,
			data: { target_id: target, photo_ids: album.photoIds, album_id: album.albumId }
		});
		expect(started.status()).toBe(200);
		const { id } = (await started.json()) as { id: string };
		const page = await open(editor, `/exports/${id}`);
		const state = page.getByTestId('run-state');
		await expect(state).toHaveText(m.export_state_failed, { timeout: 180_000 });
		const items = page.getByTestId('failed-item');
		await expect(items).toHaveCount(3);
		await expect(items.first().getByTestId('failed-reason')).toContainText(
			m.error_permission_denied
		);
		await expect(
			page.getByRole('heading', { name: say(m.export_failed_title, { count: 3 }) })
		).toBeVisible();
		expect(await overflows(page)).toBe(false);

		chmodSync(folder, 0o700);
		await items
			.first()
			.getByRole('button', { name: new RegExp(`^${m.export_retry}`) })
			.click();
		// the page follows the run by itself: no reload
		await expect(items).toHaveCount(2, { timeout: 180_000 });
		await expect(state).toHaveText(m.export_state_failed);
		expect(readdirSync(folder)).toHaveLength(1);

		await page.getByRole('button', { name: m.export_retry_all, exact: true }).click();
		await expect(state).toHaveText(m.export_state_done, { timeout: 180_000 });
		await expect(items).toHaveCount(0);
		expect(readdirSync(folder)).toHaveLength(3);
		await page.close();
	} finally {
		chmodSync(folder, 0o700);
	}
});

test('a run that waits says why, in words', async () => {
	const page = await editor.newPage();
	await page.route('**/api/v1/exports', (route) =>
		route.fulfill({
			json: [
				{
					id: '00000000-0000-4000-8000-000000000001',
					target_id: '00000000-0000-4000-8000-000000000002',
					target_name: 'Away',
					state: 'waiting',
					album_id: null,
					started_at: new Date().toISOString(),
					finished_at: null,
					error: 'export_dir_missing',
					counts: { waiting: 2, done: 1 }
				}
			]
		})
	);
	await page.goto('/exports');
	await expect(page.getByTestId('run-waiting')).toHaveText(
		say(m.export_waiting, { reason: m.error_export_dir_missing })
	);
	await page.close();
});

test('a failed update keeps the last state, says so, and goes on asking', async () => {
	const page = await editor.newPage();
	const run = {
		id: '00000000-0000-4000-8000-000000000001',
		target_id: '00000000-0000-4000-8000-000000000002',
		target_name: 'Away',
		state: 'running',
		album_id: null,
		started_at: new Date().toISOString(),
		finished_at: null,
		error: null,
		counts: { waiting: 2, done: 1 }
	};
	let asked = 0;
	await page.route('**/api/v1/exports', (route) => {
		asked++;
		// the first answer is good, the next two fail, then it works again
		if (asked === 2 || asked === 3) return route.abort();
		return route.fulfill({
			json: [{ ...run, counts: { waiting: asked > 3 ? 0 : 2, done: asked > 3 ? 3 : 1 } }]
		});
	});
	await page.goto('/exports');
	await expect(page.getByTestId('run-counts')).toContainText(
		say(m.export_progress, { done: 1, total: 3 })
	);
	await expect(page.getByTestId('update-failed')).toHaveText(m.export_update_failed, {
		timeout: 15_000
	});
	// the list stays where it was
	await expect(page.getByTestId('run-counts')).toContainText(
		say(m.export_progress, { done: 1, total: 3 })
	);
	await expect(page.getByTestId('update-failed')).toHaveCount(0, { timeout: 15_000 });
	await expect(page.getByTestId('run-counts')).toContainText(
		say(m.export_progress, { done: 3, total: 3 })
	);
	await page.close();
});

test('a viewer sees no export actions and cannot reach the export pages', async () => {
	const page = await open(viewer, `/albums/${album.albumId}`);
	await expect(tiles(page)).toHaveCount(3);
	await expect(page.getByRole('checkbox')).toHaveCount(0);
	await expect(page.getByRole('button', { name: m.export_open })).toHaveCount(0);
	await expect(page.getByRole('link', { name: m.nav_exports })).toHaveCount(0);
	for (const [path, goes] of [
		['/exports', '/'],
		[`/exports/${album.albumId}`, '/'],
		['/admin/targets', '/'],
		['/admin/export', '/']
	]) {
		await page.goto(path);
		await expect(page).toHaveURL(new RegExp(`${goes}$`));
	}
	const refused = await viewer.request.post('/api/v1/exports/preflight', {
		headers: HEADERS,
		data: { photo_ids: album.photoIds }
	});
	expect(refused.status()).toBe(403);
	// the single JPEG stays a viewer's right
	const single = await viewer.request.get(`/api/v1/photos/${album.photoIds[0]}/export`);
	expect(single.status()).toBe(200);
	await page.close();
});

test('a preview without any photo says so instead of failing', async () => {
	const page = await admin.newPage();
	await page.route('**/api/v1/export/template/preview', (route) =>
		route.fulfill({ status: 404, json: { detail: 'not_found' } })
	);
	await page.goto('/admin/export');
	await expect(page.getByTestId('template-preview')).toHaveText(m.export_preview_no_photo);
	await expect(page.getByRole('alert')).toHaveCount(0);
	await page.close();
});

test('the description template shows a live preview and is saved', async () => {
	const version = (
		(await (await admin.request.get(`/api/v1/photos/${album.photoIds[0]}`)).json()) as {
			version: number;
		}
	).version;
	const edited = await admin.request.patch(`/api/v1/photos/${album.photoIds[0]}`, {
		headers: HEADERS,
		data: { version, own_description: 'Grandma at the lake' }
	});
	expect(edited.ok()).toBe(true);

	const page = await open(admin, '/admin/export');
	const preview = page.getByTestId('template-preview');
	const box = page.getByLabel(m.export_template, { exact: true });
	await expect(preview).toContainText('Grandma at the lake');

	await box.fill('Hello {own_description}\n{date_note}');
	await expect(preview).toHaveText('Hello Grandma at the lake');
	await box.fill('{bogus} {own_description}');
	await expect(preview).toHaveText(say(m.export_unknown_placeholder, { names: 'bogus' }));
	await page.getByRole('button', { name: m.save, exact: true }).click();
	// the preview and the save both say it
	await expect(page.getByRole('alert')).toHaveText([
		say(m.export_unknown_placeholder, { names: 'bogus' }),
		say(m.export_unknown_placeholder, { names: 'bogus' })
	]);
	expect(await overflows(page)).toBe(false);

	await box.fill('Hello {own_description}\n{date_note}');
	await page.getByRole('button', { name: m.save, exact: true }).click();
	await expect(page.getByText(m.saved, { exact: true })).toBeVisible();
	await page.reload();
	await expect(box).toHaveValue('Hello {own_description}\n{date_note}');

	await page.getByRole('button', { name: m.export_template_reset, exact: true }).click();
	await page.getByRole('button', { name: m.save, exact: true }).click();
	await expect(page.getByText(m.saved, { exact: true })).toBeVisible();
	const saved = (await (await admin.request.get('/api/v1/settings/export')).json()) as {
		template: string;
	};
	expect(saved.template).toBe('{own_description}\n{back_text}\n{names}\n{caption}\n{date_note}');
	await page.close();
});
