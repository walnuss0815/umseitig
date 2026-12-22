import { expect, test, type BrowserContext, type Page } from '@playwright/test';
import {
	HEADERS,
	adminContext,
	importAlbum,
	listedPhotos,
	messagesOf,
	userContext,
	type Messages
} from './library';

test.describe.configure({ mode: 'serial' });

const ALBUM = 'Lake trip';
const PERIOD = { en: 'summer 1987', de: 'Sommer 1987' };

let m: Messages;
let locale: string;
let admin: BrowserContext;
let editor: BrowserContext;
let viewer: BrowserContext;
let album: Awaited<ReturnType<typeof importAlbum>>;

const tiles = (p: Page) => p.getByTestId('photo-tile');
const headerImage = (p: Page) => p.getByTestId('album-cover').first().locator('img');
const overflows = (p: Page) =>
	p.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
const day = (iso: string) => {
	const [year, month, date] = iso.split('-').map(Number);
	return new Intl.DateTimeFormat(locale, { dateStyle: 'long' }).format(
		new Date(year, month - 1, date)
	);
};

async function open(context: BrowserContext, path = `/albums/${album.albumId}`) {
	const page = await context.newPage();
	await page.goto(path);
	return page;
}

const detail = async (context: BrowserContext) =>
	(await (await context.request.get(`/api/v1/albums/${album.albumId}`)).json()) as {
		name: string;
		description: string | null;
		notes: string | null;
		place_name: string | null;
		period_text: string | null;
		period_start: string | null;
		period_end: string | null;
		cover_side_id: string | null;
		cover: { side_id: string } | null;
		version: number;
		photo_count: number;
	};

test.beforeAll(async ({ browser }, testInfo) => {
	m = messagesOf(testInfo);
	locale = testInfo.project.use.locale ?? 'en-US';
	admin = await adminContext(browser, testInfo);
	editor = await userContext(browser, testInfo, admin, 'albumeditor', 'editor');
	viewer = await userContext(browser, testInfo, admin, 'albumviewer', 'viewer');
	album = await importAlbum(admin.request, testInfo, ALBUM, 3);
});

test.afterAll(async () => {
	await Promise.all([admin, editor, viewer].map((context) => context?.close()));
});

test('the album list shows the envelope as cover, with the counts', async () => {
	const page = await open(editor, '/albums');
	const card = page.getByTestId('album-card').filter({ hasText: ALBUM });
	await expect(card).toHaveCount(1);
	await expect(
		card.getByText(
			m.album_counts.replace('{photos}', '3').replace('{dated}', '0').replace('{reviewed}', '0')
		)
	).toBeVisible();
	await expect(card.getByText(m.album_no_period)).toBeVisible();
	await expect(card.locator('img')).toHaveAttribute(
		'src',
		new RegExp(`/api/v1/sides/${album.envelopeSideId}/preview/400\\?v=\\d+$`)
	);
	expect(await overflows(page)).toBe(false);
	await page.close();
});

test('the envelope is the cover and never a tile of the grid', async () => {
	const page = await open(editor);
	await expect(page.getByRole('heading', { name: ALBUM, level: 1 })).toBeVisible();
	await expect(headerImage(page)).toHaveAttribute('src', new RegExp(album.envelopeSideId));
	await expect(tiles(page)).toHaveCount(3);
	const sources = await page
		.locator('[data-testid=photo-tile] img')
		.evaluateAll((imgs) => imgs.map((img) => img.getAttribute('src') ?? ''));
	expect(sources).toHaveLength(3);
	for (const src of sources) expect(src).not.toContain(album.envelopeSideId);
	// nor does the list of the API, with or without the album filter
	for (const filter of [`&album_id=${album.albumId}`, '']) {
		expect(await listedPhotos(editor.request, filter)).not.toContain(album.envelopeSideId);
	}
	expect(await overflows(page)).toBe(false);
	await page.close();
});

test('an editor creates an album', async () => {
	const page = await open(editor, '/albums');
	await page.getByRole('button', { name: m.album_create, exact: true }).click();
	await page.getByLabel(m.album_name, { exact: true }).fill('  Winter walk ');
	await page.getByRole('button', { name: m.album_create_submit, exact: true }).click();
	await expect(page).toHaveURL(/\/albums\/[0-9a-f-]+$/);
	await expect(page.getByRole('heading', { name: 'Winter walk', level: 1 })).toBeVisible();
	await expect(page.getByText(m.album_empty)).toBeVisible();
	await page.goto('/albums');
	await expect(page.getByTestId('album-card').filter({ hasText: 'Winter walk' })).toHaveCount(1);
	await page.close();
});

test('the fields are edited, the period is read live and shown after the save', async () => {
	const page = await open(editor);
	await page.getByRole('button', { name: m.album_edit, exact: true }).click();
	await page.getByLabel(m.album_name, { exact: true }).fill('Lake trip 1987');
	await page.getByLabel(m.album_description, { exact: true }).fill('A week at the lake');
	await page.getByLabel(m.bulk_place_name, { exact: true }).fill('Lake Constance');
	await page.getByLabel(m.bulk_place_latitude, { exact: true }).fill('47,6');
	await page.getByLabel(m.bulk_place_longitude, { exact: true }).fill('9.3');
	await page.getByLabel(m.album_notes, { exact: true }).fill('Scanned from the red box');

	// a text nobody can read is shown and nothing is saved
	await page.getByLabel(m.album_period, { exact: true }).fill('some day');
	await expect(page.getByText(m.error_unrecognised)).toBeVisible();
	await page.getByRole('button', { name: m.save, exact: true }).click();
	await expect(page.getByRole('alert').filter({ hasText: m.error_unrecognised })).toBeVisible();
	expect((await detail(admin)).name).toBe(ALBUM);

	await page
		.getByLabel(m.album_period, { exact: true })
		.fill(PERIOD[locale.startsWith('de') ? 'de' : 'en']);
	await expect(
		page.getByRole('status').filter({ hasText: m.bulk_date_result.replace('{date}', '') })
	).toBeVisible();
	await page.getByRole('button', { name: m.save, exact: true }).click();
	await expect(page.getByRole('status').filter({ hasText: m.saved })).toBeVisible();

	// the start and end the server derived from the text
	const period = page.getByTestId('album-period');
	await expect(period).toContainText(`${day('1987-06-01')} – ${day('1987-08-31')}`);
	await expect(page.getByRole('heading', { name: 'Lake trip 1987', level: 1 })).toBeVisible();
	const saved = await detail(admin);
	expect(saved).toMatchObject({
		name: 'Lake trip 1987',
		description: 'A week at the lake',
		place_name: 'Lake Constance',
		notes: 'Scanned from the red box',
		period_start: '1987-06-01',
		period_end: '1987-08-31'
	});

	// a cleared period is cleared
	await page.getByLabel(m.album_period, { exact: true }).fill('');
	await page.getByRole('button', { name: m.save, exact: true }).click();
	await expect(period).toHaveCount(0);
	expect((await detail(admin)).period_start).toBeNull();
	await page.close();
});

test('a half-given place is refused before it is sent', async () => {
	const page = await open(editor);
	await page.getByRole('button', { name: m.album_edit, exact: true }).click();
	await page.getByLabel(m.bulk_place_latitude, { exact: true }).fill('');
	await expect(page.getByRole('alert').filter({ hasText: m.bulk_place_pair })).toBeVisible();
	await expect(page.getByRole('button', { name: m.save, exact: true })).toBeDisabled();
	await page.close();
});

test('the cover is chosen from the photos, the envelope or automatic', async () => {
	const page = await open(editor);
	const first = album.frontSideIds[0];
	await tiles(page).first().getByRole('checkbox').click();
	await page.getByRole('button', { name: m.album_use_cover }).click();
	await expect(headerImage(page)).toHaveAttribute('src', new RegExp(first));
	expect((await detail(admin)).cover_side_id).toBe(first);

	// one photo is the cover, so it is a choice only for exactly one
	await tiles(page).nth(1).getByRole('checkbox').click();
	await expect(page.getByRole('button', { name: m.album_use_cover })).toHaveCount(0);
	await page.getByRole('button', { name: m.select_clear }).click();

	const now = (kind: string) =>
		page.getByTestId('cover-now').filter({
			hasText: m.album_cover_now.replace('{kind}', kind)
		});
	await page.getByRole('button', { name: m.album_edit, exact: true }).click();
	await expect(now(m.album_cover_photo)).toBeVisible();
	await page.getByRole('button', { name: m.album_cover_envelope }).click();
	await expect(headerImage(page)).toHaveAttribute('src', new RegExp(album.envelopeSideId));
	expect((await detail(admin)).cover_side_id).toBe(album.envelopeSideId);
	await expect(now(m.album_cover_envelope)).toBeVisible();
	await expect(page.getByRole('button', { name: m.album_cover_envelope })).toHaveAttribute(
		'aria-pressed',
		'true'
	);
	await expect(page.getByRole('button', { name: m.album_cover_auto })).toHaveAttribute(
		'aria-pressed',
		'false'
	);

	await page.getByRole('button', { name: m.album_cover_auto }).click();
	await expect.poll(async () => (await detail(admin)).cover_side_id).toBeNull();
	// automatic means the envelope again
	await expect(headerImage(page)).toHaveAttribute('src', new RegExp(album.envelopeSideId));
	await page.close();
});

test('a photo leaves the album and stays in the library', async () => {
	const page = await open(editor);
	const gone = album.photoIds[0];
	await tiles(page).first().getByRole('checkbox').click();
	await page.getByRole('button', { name: m.album_remove_photos }).click();
	await expect(tiles(page)).toHaveCount(2);
	await expect(
		page.getByText(
			m.album_counts.replace('{photos}', '2').replace('{dated}', '0').replace('{reviewed}', '0')
		)
	).toBeVisible();
	expect((await editor.request.get(`/api/v1/photos/${gone}`)).status()).toBe(200);

	const back = await editor.request.post(`/api/v1/albums/${album.albumId}/photos`, {
		headers: HEADERS,
		data: { photo_ids: [gone] }
	});
	expect(back.ok()).toBe(true);
	await page.close();
});

test('a stale save shows the conflict, and the user decides', async () => {
	const stale = await open(editor);
	await stale.getByRole('button', { name: m.album_edit, exact: true }).click();
	await expect(stale.getByLabel(m.album_name, { exact: true })).toHaveValue('Lake trip 1987');

	// someone else saves first
	const current = await detail(admin);
	const other = await admin.request.patch(`/api/v1/albums/${album.albumId}`, {
		headers: HEADERS,
		data: { description: 'Changed by someone', notes: 'their notes', version: current.version }
	});
	expect(other.ok()).toBe(true);

	await stale.getByLabel(m.album_description, { exact: true }).fill('My description');
	await stale.getByRole('button', { name: m.save, exact: true }).click();
	const dialog = stale.getByRole('dialog', { name: m.album_conflict_title });
	await expect(dialog).toBeVisible();
	await expect(dialog.getByText('Changed by someone')).toBeVisible();
	await expect(dialog.getByText('My description')).toBeVisible();
	// the field the other one changed and we did not is no part of it
	await expect(dialog.getByText('their notes')).toHaveCount(0);
	expect((await detail(admin)).description).toBe('Changed by someone');

	await dialog.getByRole('button', { name: m.photopage_conflict_keep }).click();
	await expect(dialog).toHaveCount(0);
	await expect(stale.getByRole('status').filter({ hasText: m.saved })).toBeVisible();
	const kept = await detail(admin);
	expect(kept.description).toBe('My description');
	expect(kept.notes).toBe('their notes');

	// the other way: take what is there
	const next = await detail(admin);
	await admin.request.patch(`/api/v1/albums/${album.albumId}`, {
		headers: HEADERS,
		data: { description: 'Third version', version: next.version }
	});
	await stale.getByLabel(m.album_description, { exact: true }).fill('Lost wish');
	await stale.getByRole('button', { name: m.save, exact: true }).click();
	await expect(dialog).toBeVisible();
	await dialog.getByRole('button', { name: m.photopage_conflict_take }).click();
	await expect(dialog).toHaveCount(0);
	await expect(stale.getByLabel(m.album_description, { exact: true })).toHaveValue('Third version');
	expect((await detail(admin)).description).toBe('Third version');
	await stale.close();
});

test('a viewer sees the album without any editing', async () => {
	const page = await open(viewer);
	await expect(page.getByRole('heading', { name: 'Lake trip 1987', level: 1 })).toBeVisible();
	await expect(page.getByText('Third version')).toBeVisible();
	await expect(tiles(page)).toHaveCount(3);
	await expect(page.getByRole('button', { name: m.album_edit, exact: true })).toHaveCount(0);
	await expect(page.getByRole('button', { name: m.album_delete })).toHaveCount(0);
	await expect(page.getByRole('checkbox')).toHaveCount(0);
	await page.goto('/albums');
	await expect(page.getByRole('button', { name: m.album_create })).toHaveCount(0);
	await expect(page.getByTestId('album-card').filter({ hasText: 'Lake trip 1987' })).toHaveCount(1);
	await page.close();
});

test('tags are renamed and deleted in the library', async () => {
	const listed = await editor.request.get(`/api/v1/photos?album_id=${album.albumId}&limit=100`);
	const items = ((await listed.json()) as { items: { id: string; version: number }[] }).items;
	const tagged = await editor.request.post('/api/v1/photos/bulk', {
		headers: HEADERS,
		data: {
			items: items.map(({ id, version }) => ({ photo_id: id, version })),
			set: { add_tags: ['Holiday', 'Beach'] }
		}
	});
	expect(tagged.ok()).toBe(true);

	const page = await open(editor, '/albums');
	await page.getByRole('link', { name: m.tags_title }).click();
	await expect(page).toHaveURL(/\/tags$/);
	const nav = page.getByRole('navigation', { name: m.nav_main });
	await expect(nav.getByRole('button', { name: new RegExp('^' + m.nav_more) })).toHaveAttribute(
		'aria-current',
		'page'
	);
	await expect(nav.getByRole('link', { name: m.nav_albums })).not.toHaveAttribute('aria-current');
	const row = (name: string) => page.getByRole('row').filter({ hasText: name });
	await expect(row('Holiday')).toContainText('3');
	await expect(row('Beach')).toContainText('3');

	// a name that exists, whatever its case, is refused with the reason
	await page.getByRole('button', { name: `${m.tags_rename}: Holiday` }).click();
	const rename = page.getByRole('dialog', {
		name: m.tags_rename_title.replace('{name}', 'Holiday')
	});
	await rename.getByLabel(m.tag_name, { exact: true }).fill('beach');
	await rename.getByRole('button', { name: m.save, exact: true }).click();
	await expect(rename.getByRole('alert')).toHaveText(m.error_tag_exists);

	await rename.getByLabel(m.tag_name, { exact: true }).fill('Vacation');
	await rename.getByRole('button', { name: m.save, exact: true }).click();
	await expect(rename).toHaveCount(0);
	await expect(row('Vacation')).toContainText('3');
	await expect(row('Holiday')).toHaveCount(0);

	// deleting asks first and says how many photos lose the tag
	await page.getByRole('button', { name: `${m.tags_delete}: Beach` }).click();
	const confirm = page.getByRole('dialog', {
		name: m.tags_delete_title.replace('{name}', 'Beach')
	});
	await expect(confirm).toContainText(m.tags_delete_text.replace('{count}', '3'));
	await confirm.getByRole('button', { name: m.check_cancel }).click();
	await expect(row('Beach')).toHaveCount(1);
	await page.getByRole('button', { name: `${m.tags_delete}: Beach` }).click();
	await confirm.getByRole('button', { name: m.tags_delete }).click();
	await expect(row('Beach')).toHaveCount(0);
	await expect(page.getByRole('heading', { name: m.tags_title })).toBeFocused();
	expect(await overflows(page)).toBe(false);
	// the photos stay
	const after = await editor.request.get(`/api/v1/photos?album_id=${album.albumId}&limit=100`);
	expect(((await after.json()) as { items: unknown[] }).items).toHaveLength(3);
	await page.close();
});

test('a viewer sees the tags but cannot change them', async () => {
	const page = await open(viewer, '/albums');
	await expect(page.getByRole('link', { name: m.tags_title })).toHaveCount(0);
	await page.goto('/tags');
	await expect(page).toHaveURL(/\/tags$/);
	await expect(page.getByRole('row').nth(1)).toBeVisible();
	await expect(page.getByRole('button', { name: new RegExp(m.tags_rename) })).toHaveCount(0);
	await expect(page.getByRole('button', { name: new RegExp(m.tags_delete) })).toHaveCount(0);
	await page.close();
});

test('deleting an album keeps its photos and drops the envelope', async () => {
	const doomed = await importAlbum(admin.request, test.info(), 'Doomed album', 2);
	const page = await open(editor, `/albums/${doomed.albumId}`);
	await expect(tiles(page)).toHaveCount(2);
	await page.getByRole('button', { name: m.album_delete }).click();
	const dialog = page.getByRole('dialog', {
		name: m.album_delete_title.replace('{name}', 'Doomed album')
	});
	// the dialog says the photos stay, and cancelling changes nothing
	await expect(dialog).toContainText(
		`${m.album_delete_lead_envelope} ${m.album_delete_photos.replace('{count}', '2')}`
	);
	await dialog.getByRole('button', { name: m.check_cancel }).click();
	expect((await editor.request.get(`/api/v1/albums/${doomed.albumId}`)).status()).toBe(200);

	await page.getByRole('button', { name: m.album_delete }).click();
	await dialog.getByRole('button', { name: m.album_delete }).click();
	await expect(page).toHaveURL(/\/albums$/);
	await expect(page.getByTestId('album-card').filter({ hasText: 'Doomed album' })).toHaveCount(0);
	expect((await editor.request.get(`/api/v1/albums/${doomed.albumId}`)).status()).toBe(404);

	for (const id of doomed.photoIds) {
		expect((await editor.request.get(`/api/v1/photos/${id}`)).status()).toBe(200);
	}
	// the envelope scan went with the album
	expect(
		(await editor.request.get(`/api/v1/sides/${doomed.envelopeSideId}/preview/400`)).ok()
	).toBe(false);
	await page.close();
});

test('an id that is no album id says so too', async () => {
	const page = await open(editor, '/albums/not-an-id');
	await expect(page.getByText(m.album_missing)).toBeVisible();
	await page.close();
});

test('an album that does not exist says so', async () => {
	const page = await open(editor, '/albums/00000000-0000-4000-8000-000000000000');
	await expect(page.getByText(m.album_missing)).toBeVisible();
	await page.close();
});
