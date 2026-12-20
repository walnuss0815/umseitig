import { expect, test, type BrowserContext, type Page } from '@playwright/test';
import {
	HEADERS,
	adminContext,
	importAlbum,
	messagesOf,
	userContext,
	type Messages
} from './library';

test.describe.configure({ mode: 'serial' });

const ALBUM = 'Trash album';

let m: Messages;
let admin: BrowserContext;
let editor: BrowserContext;
let viewer: BrowserContext;
let album: Awaited<ReturnType<typeof importAlbum>>;

const tiles = (p: Page) => p.getByTestId('photo-tile');
const bar = (p: Page) => p.getByRole('region', { name: m.select_bar });
const overflows = (p: Page) =>
	p.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
// The earlier specs leave trashed photos and discarded images behind; ours are found by picture.
const trashTile = (p: Page, sideId: string) =>
	p.getByTestId('trash-tile').filter({ has: p.locator(`img[src*="${sideId}"]`) });

// How many undated photos the library lists: a standalone photo, which is what a restored image of
// a finished import becomes, has no date.
async function undated(context: BrowserContext) {
	let count = 0;
	let cursor = '';
	do {
		const response = await context.request.get(`/api/v1/photos?undated=1&limit=500${cursor}`);
		const page = (await response.json()) as { items: unknown[]; next_cursor: string | null };
		count += page.items.length;
		cursor = page.next_cursor ? `&cursor=${encodeURIComponent(page.next_cursor)}` : '';
	} while (cursor);
	return count;
}

test.beforeAll(async ({ browser }, testInfo) => {
	m = messagesOf(testInfo);
	admin = await adminContext(browser, testInfo);
	editor = await userContext(browser, testInfo, admin, 'trasheditor', 'editor');
	viewer = await userContext(browser, testInfo, admin, 'trashviewer', 'viewer');
	album = await importAlbum(admin.request, testInfo, ALBUM, 3, true);
});

test.afterAll(async () => {
	await Promise.all([admin, editor, viewer].map((context) => context?.close()));
});

test('photos trashed from the grid appear in the trash with their days left', async () => {
	const page = await editor.newPage();
	await page.goto(`/?album_id=${album.albumId}`);
	await expect(tiles(page)).toHaveCount(3);
	await page.getByLabel(m.select_all_loaded.replace('{count}', '3'), { exact: true }).check();
	await bar(page).getByRole('button', { name: m.bulk_trash, exact: true }).click();
	const confirm = page.getByRole('dialog', { name: m.bulk_trash_title.replace('{count}', '3') });
	await confirm.getByRole('button', { name: m.bulk_trash, exact: true }).click();
	await expect(tiles(page)).toHaveCount(0);

	await page.getByRole('link', { name: m.nav_trash }).last().click();
	await expect(page).toHaveURL(/\/trash$/);
	await expect(page.getByRole('heading', { name: m.trash_title, level: 1 })).toBeVisible();
	for (const side of album.frontSideIds) {
		const tile = trashTile(page, side);
		await expect(tile).toHaveCount(1);
		await expect(tile.getByText(m.trash_days.replace('{count}', '30'))).toBeVisible();
		// the automatic crop may have given the side a newer version
		await expect(tile.locator('img')).toHaveAttribute(
			'src',
			new RegExp(`^/api/v1/sides/${side}/preview/400\\?v=\\d+$`)
		);
	}
	expect(await overflows(page)).toBe(false);
	await page.close();
});

test('the trash says what restoring a discarded image does', async () => {
	const page = await editor.newPage();
	await page.goto('/trash');
	const sides = page.getByRole('region', { name: m.trash_sides, exact: true });
	await expect(trashTile(page, album.discardedSideId)).toHaveCount(1);
	await expect(sides.getByText(m.trash_sides_note, { exact: true })).toBeVisible();
	await expect(sides.getByText(m.trash_sides_note_closed, { exact: true })).toBeVisible();
	await page.close();
});

test('restoring brings photos back to the grid', async () => {
	const page = await editor.newPage();
	await page.goto('/trash');
	await trashTile(page, album.frontSideIds[0]).getByRole('checkbox').click();
	await trashTile(page, album.frontSideIds[1]).getByRole('checkbox').click();
	await expect(bar(page).getByText(m.select_count.replace('{count}', '2'))).toBeVisible();
	await bar(page).getByRole('button', { name: m.trash_restore }).click();
	await expect(page.getByText(m.trash_restored.replace('{count}', '2'))).toBeVisible();
	await expect(trashTile(page, album.frontSideIds[0])).toHaveCount(0);
	await expect(trashTile(page, album.frontSideIds[1])).toHaveCount(0);
	await expect(trashTile(page, album.frontSideIds[2])).toHaveCount(1);
	await expect(bar(page)).toHaveCount(0);
	await expect(page.getByRole('heading', { name: m.trash_title })).toBeFocused();

	await page.goto(`/?album_id=${album.albumId}`);
	await expect(tiles(page)).toHaveCount(2);
	await page.close();
});

test('a discarded image of a finished import comes back as a photo of its own', async () => {
	const before = await undated(editor);
	const page = await editor.newPage();
	await page.goto('/trash');
	await trashTile(page, album.discardedSideId).getByRole('checkbox').click();
	await bar(page).getByRole('button', { name: m.trash_restore }).click();
	await expect(page.getByText(m.trash_restored.replace('{count}', '1'))).toBeVisible();
	await expect(trashTile(page, album.discardedSideId)).toHaveCount(0);
	await expect.poll(() => undated(editor)).toBe(before + 1);
	await page.close();
});

test('an editor cannot delete for good', async () => {
	const page = await editor.newPage();
	await page.goto('/trash');
	await trashTile(page, album.frontSideIds[2]).getByRole('checkbox').click();
	await expect(bar(page).getByRole('button', { name: m.trash_restore })).toBeVisible();
	await expect(bar(page).getByRole('button', { name: m.trash_delete })).toHaveCount(0);
	const refused = await editor.request.post('/api/v1/trash/delete', {
		headers: HEADERS,
		data: { photo_ids: [album.photoIds[2]] }
	});
	expect(refused.status()).toBe(403);
	await page.close();
});

test('a viewer has no trash', async () => {
	const page = await viewer.newPage();
	await page.goto('/trash');
	await expect(page).toHaveURL(/\/$/);
	await expect(page.getByRole('link', { name: m.nav_trash })).toHaveCount(0);
	await page.close();
});

test('an admin deletes for good after a confirmation with the count', async () => {
	const page = await admin.newPage();
	await page.goto('/trash');
	const tile = trashTile(page, album.frontSideIds[2]);
	await tile.getByRole('checkbox').click();
	await bar(page).getByRole('button', { name: m.trash_delete }).click();
	const confirm = page.getByRole('dialog', { name: m.trash_delete_title_one });
	await expect(confirm).toContainText(m.trash_delete_text);
	await confirm.getByRole('button', { name: m.check_cancel }).click();
	await expect(tile).toHaveCount(1);

	await bar(page).getByRole('button', { name: m.trash_delete }).click();
	await confirm.getByRole('button', { name: m.trash_delete }).click();
	await expect(page.getByText(m.trash_deleted.replace('{count}', '1'))).toBeVisible();
	await expect(tile).toHaveCount(0);
	await expect(page.getByRole('heading', { name: m.trash_title })).toBeFocused();
	expect((await admin.request.get(`/api/v1/photos/${album.photoIds[2]}`)).status()).toBe(404);
	await page.close();
});

test('a stale trash list says what happened and reloads', async () => {
	const photoId = album.photoIds[0];
	const { version } = (await (await editor.request.get(`/api/v1/photos/${photoId}`)).json()) as {
		version: number;
	};
	const trashed = await editor.request.post('/api/v1/photos/bulk', {
		headers: HEADERS,
		data: { items: [{ photo_id: photoId, version }], set: { trash: true } }
	});
	expect(trashed.ok()).toBe(true);

	const page = await editor.newPage();
	await page.goto('/trash');
	const tile = trashTile(page, album.frontSideIds[0]);
	await expect(tile).toHaveCount(1);
	// someone else restores the photo while the page is open
	const restored = await admin.request.post('/api/v1/trash/restore', {
		headers: HEADERS,
		data: { photo_ids: [photoId] }
	});
	expect(restored.ok()).toBe(true);
	await tile.getByRole('checkbox').click();
	await bar(page).getByRole('button', { name: m.trash_restore }).click();
	await expect(page.getByText(m.error_not_in_trash)).toBeVisible();
	// only a refusal for a later merge marks photos to restore first
	await expect(page.getByTestId('trash-blocking')).toHaveCount(0);
	await expect(tile).toHaveCount(0);
	await page.close();
});
