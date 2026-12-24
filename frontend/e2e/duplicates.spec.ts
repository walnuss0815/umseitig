import {
	expect,
	test,
	type APIRequestContext,
	type BrowserContext,
	type Page
} from '@playwright/test';
import {
	HEADERS,
	adminContext,
	importAlbum,
	listPhotos,
	messagesOf,
	openNav,
	userContext,
	type Messages
} from './library';

test.describe.configure({ mode: 'serial' });

type Photo = {
	id: string;
	version: number;
	caption: string | null;
	tags: { name: string }[];
	front: { id: string };
	deleted_at: string | null;
	quality: { total: number } | null;
};
type Pair = { a: Photo; b: Photo; suggested_keep: string | null };
type Imported = Awaited<ReturnType<typeof importAlbum>>;

// The grid lists this many photos before it asks for more.
const GRID_PAGE = 120;

let m: Messages;
let admin: BrowserContext;
let viewer: BrowserContext;
// the same two scans in three albums: each photo has a twin in the other albums
let one: Imported;
let two: Imported;
let three: Imported;
// the three twins of the first scan, and of the second
let first: string[] = [];
let second: string[] = [];
// the pair merged in the UI: `a` went to the trash, `b` kept
let merged: Pair;

const overflows = (p: Page) =>
	p.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
const fill = (text: string, values: Record<string, string>) =>
	Object.entries(values).reduce((out, [k, v]) => out.replaceAll(`{${k}}`, v), text);
const trashTile = (p: Page, sideId: string) =>
	p.getByTestId('trash-tile').filter({ has: p.locator(`img[src*="${sideId}"]`) });
const bar = (p: Page) => p.getByRole('region', { name: m.select_bar });
const badge = (p: Page) => p.getByTestId('nav-badge').last().locator('[aria-hidden]');

async function openPairs(request: APIRequestContext): Promise<{ items: Pair[]; count: number }> {
	const items: Pair[] = [];
	let cursor = '';
	let count: number | undefined;
	do {
		const response = await request.get(`/api/v1/duplicates?limit=200${cursor}`);
		expect(response.ok()).toBe(true);
		const page = (await response.json()) as {
			items: Pair[];
			next_cursor: string | null;
			open_count: number;
		};
		items.push(...page.items);
		count = page.open_count;
		cursor = page.next_cursor ? `&cursor=${encodeURIComponent(page.next_cursor)}` : '';
	} while (cursor);
	return { items, count: count ?? 0 };
}

const between = (items: Pair[], x: string, y: string) =>
	items.find((p) => [p.a.id, p.b.id].sort().join() === [x, y].sort().join());

// A write waits for a background job that holds the database, up to the busy timeout of the server:
// its toast and its effect come only then.
const BACKGROUND = 30_000;
const decided = (x: string, y: string) =>
	expect.poll(() => isOpen(x, y), { timeout: BACKGROUND }).toBe(false);

const isOpen = async (x: string, y: string) =>
	between((await openPairs(admin.request)).items, x, y) !== undefined;

async function photo(request: APIRequestContext, id: string): Promise<Photo> {
	const response = await request.get(`/api/v1/photos/${id}`);
	expect(response.ok()).toBe(true);
	return (await response.json()) as Photo;
}

async function edit(id: string, fields: Record<string, unknown>) {
	const { version } = await photo(admin.request, id);
	const response = await admin.request.patch(`/api/v1/photos/${id}`, {
		headers: HEADERS,
		data: { version, ...fields }
	});
	expect(response.ok()).toBe(true);
}

// Merges through the API; both photos have a back, which `choices` has to settle.
async function merge(keep: string, other: string, choices: Record<string, string>) {
	const versions = {
		a: (await photo(admin.request, keep)).version,
		b: (await photo(admin.request, other)).version
	};
	const response = await admin.request.post(`/api/v1/duplicates/${keep}/${other}/merge`, {
		headers: HEADERS,
		data: { keep, versions, choices }
	});
	expect(response.status()).toBe(200);
}

// Opens the list and pages with "Next pair" until the two photos are on screen.
async function showPair(page: Page, x: string, y: string) {
	await page.goto('/duplicates');
	const wanted = [x, y].sort().join();
	const position = page.getByTestId('position');
	await expect(page.getByTestId('pair')).toBeVisible();
	for (let step = 0; step < 300; step++) {
		const shown = [
			await page.getByTestId('pair-a').getAttribute('data-photo'),
			await page.getByTestId('pair-b').getAttribute('data-photo')
		]
			.sort()
			.join();
		if (shown === wanted) return;
		const before = (await position.textContent()) ?? '';
		const next = page.getByRole('button', { name: m.duplicates_next });
		await expect(next).toBeEnabled();
		await next.click();
		await expect(position).not.toHaveText(before);
	}
	throw new Error('the pair is not in the list');
}

test.beforeAll(async ({ browser }, testInfo) => {
	m = messagesOf(testInfo);
	admin = await adminContext(browser, testInfo);
	viewer = await userContext(browser, testInfo, admin, 'dupviewer', 'viewer');
	one = await importAlbum(admin.request, testInfo, 'Dup one', 2);
});

// an import each: the hooks have their own time
test.beforeAll(async () => {
	two = await importAlbum(admin.request, test.info(), 'Dup two', 2);
});

test.beforeAll(async () => {
	three = await importAlbum(admin.request, test.info(), 'Dup three', 2);
});

test.afterAll(async () => {
	await Promise.all([admin, viewer].map((context) => context?.close()));
});

test('the same scans in three albums make pairs', async () => {
	test.setTimeout(240_000);
	const triples = async () => {
		const { items } = await openPairs(admin.request);
		return one.photoIds.map((x) => {
			const twin = (album: Imported) => album.photoIds.find((y) => between(items, x, y));
			const [y, z] = [twin(two), twin(three)];
			return y && z && between(items, y, z) ? [x, y, z] : null;
		});
	};
	// the analysis finds identical files by itself: wait until every twin is paired
	await expect.poll(async () => (await triples()).every(Boolean), { timeout: 180_000 }).toBe(true);
	[first, second] = (await triples()) as string[][];
	// the two scans are not twins of each other
	expect(new Set([...first, ...second]).size).toBe(6);
});

test('a viewer has no duplicates', async () => {
	const page = await viewer.newPage();
	await page.goto('/duplicates');
	await expect(page).toHaveURL(/\/$/);
	await expect(page.getByRole('link', { name: m.nav_duplicates })).toHaveCount(0);
	await page.close();
});

test('the open pairs are counted in the navigation', async () => {
	const page = await admin.newPage();
	await page.goto('/albums');
	const { count } = await openPairs(admin.request);
	expect(count).toBeGreaterThanOrEqual(6);
	await expect(badge(page)).toHaveText(String(count));
	await openNav(page, m, m.nav_duplicates);
	await expect(page).toHaveURL(/\/duplicates$/);
	await expect(page.getByRole('heading', { name: m.duplicates_title, level: 1 })).toBeVisible();
	await expect(page.getByTestId('position')).toHaveText(
		fill(m.duplicates_position, { position: '1', count: String(count) })
	);
	await expect(badge(page)).toHaveText(String(count));
	expect(await overflows(page)).toBe(false);
	await page.close();
});

test('two scans side by side: the suggested one is kept, the keys choose', async () => {
	test.setTimeout(240_000);
	const [x, y] = first;
	const pair = between((await openPairs(admin.request)).items, x, y) as Pair;
	await edit(pair.a.id, { caption: 'Lake', tags: ['left'] });
	await edit(pair.b.id, { caption: 'Sea', tags: ['right'] });

	const page = await admin.newPage();
	await showPair(page, x, y);
	const left = page.getByTestId('pair-a');
	const right = page.getByTestId('pair-b');
	await expect(left.getByTestId('pair-a-caption')).toHaveText('Lake');
	await expect(right.getByTestId('pair-b-caption')).toHaveText('Sea');
	await expect(left.getByTestId('pair-a-tags')).toHaveText('left');
	await expect(left.locator('img').first()).toHaveAttribute(
		'src',
		new RegExp(`^/api/v1/sides/${pair.a.front.id}/preview/400\\?v=\\d+$`)
	);
	await expect(page.getByTestId('kind')).toHaveText(m.duplicates_kind_identical);
	// the suggested photo is marked, and kept at first
	await expect(page.getByTestId('suggested')).toHaveCount(pair.suggested_keep ? 1 : 0);
	await expect(pair.suggested_keep === pair.b.id ? right : left).toHaveAttribute(
		'data-kept',
		'true'
	);
	expect(await overflows(page)).toBe(false);

	await page.keyboard.press('ArrowRight');
	await expect(right).toHaveAttribute('data-kept', 'true');
	await expect(left).toHaveAttribute('data-kept', 'false');
	await expect(page.getByTestId('merge')).toHaveText(m.duplicates_merge_right);
	await page.keyboard.press('ArrowLeft');
	await expect(left).toHaveAttribute('data-kept', 'true');
	await expect(page.getByTestId('merge')).toHaveText(m.duplicates_merge_left);
	await right.getByRole('radio').check();
	await expect(right).toHaveAttribute('data-kept', 'true');
	// on a radio button the focus goes with the choice
	await page.keyboard.press('ArrowLeft');
	await expect(left).toHaveAttribute('data-kept', 'true');
	await expect(left.getByRole('radio')).toBeFocused();
	await page.close();
});

test('Enter merges, with a choice for every field both photos have', async () => {
	test.setTimeout(240_000);
	const [x, y] = first;
	merged = between((await openPairs(admin.request)).items, x, y) as Pair;

	const page = await admin.newPage();
	await showPair(page, x, y);
	await page.keyboard.press('ArrowRight');
	await expect(page.getByTestId('pair-b')).toHaveAttribute('data-kept', 'true');
	// Enter on a button is the button's; on the radio of the choice it merges
	await page.getByTestId('pair-b').getByRole('radio').focus();
	await page.keyboard.press('Enter');

	const dialog = page.getByRole('dialog', {
		name: fill(m.duplicates_merge_title, { side: m.duplicates_right })
	});
	await expect(dialog).toBeVisible();
	await expect(dialog.getByTestId('choice-caption')).toBeVisible();
	await expect(dialog.getByTestId('choice-back')).toBeVisible();
	// only what both have and what differs
	await expect(dialog.getByTestId('choice-date')).toHaveCount(0);
	await expect(dialog.getByTestId('choice-place')).toHaveCount(0);
	await expect(dialog.getByTestId('choice-own_description')).toHaveCount(0);
	await expect(dialog.getByTestId('note-back')).toHaveText(m.duplicates_merge_note_back);
	await expect(dialog).toContainText(m.duplicates_merge_note_trash);
	await expect(dialog).toContainText(m.duplicates_merge_note_exported);
	expect(await overflows(page)).toBe(false);

	// the keeper's own value is the first choice; the other photo's caption is picked here
	const other = fill(m.duplicates_merge_other, { side: m.duplicates_left, value: 'Lake' });
	await dialog.getByTestId('choice-caption').getByRole('radio', { name: other }).check();
	await dialog.getByRole('button', { name: m.duplicates_merge, exact: true }).click();
	await expect(page.getByText(m.duplicates_merged)).toBeVisible();
	await expect(dialog).toHaveCount(0);

	const keeper = await photo(admin.request, merged.b.id);
	expect(keeper.caption).toBe('Lake');
	expect(keeper.tags.map((t) => t.name).sort()).toEqual(['left', 'right']);
	expect((await photo(admin.request, merged.a.id)).deleted_at).not.toBeNull();
	// the pair is decided: it left the list
	expect(await isOpen(x, y)).toBe(false);
	await page.close();
});

test('the trash says what the photo was merged into, and restoring undoes the merge', async () => {
	test.setTimeout(240_000);
	const [x, y] = first;
	const page = await admin.newPage();
	await page.goto('/trash');
	const tile = trashTile(page, merged.a.front.id);
	await expect(tile).toHaveCount(1);
	await expect(tile.getByTestId('merged-into')).toHaveText(m.trash_merged_into);
	await expect(tile.getByTestId('merged-into')).toHaveAttribute('href', `/photos/${merged.b.id}`);
	await expect(page.getByTestId('trash-merged-note')).toHaveText(m.trash_merged_note);
	expect(await overflows(page)).toBe(false);

	await tile.getByRole('checkbox').click();
	await bar(page).getByRole('button', { name: m.trash_restore }).click();
	await expect(page.getByText(m.trash_restored.replace('{count}', '1'))).toBeVisible();
	await expect(tile).toHaveCount(0);
	await expect(page.getByTestId('trash-kept')).toHaveCount(0);
	// the undone merge opens the pair again: the badge counts it
	await expect(badge(page)).toHaveText(String((await openPairs(admin.request)).count));

	// both photos are as before the merge, and the pair is open again
	const keeper = await photo(admin.request, merged.b.id);
	expect(keeper.caption).toBe('Sea');
	expect(keeper.tags.map((t) => t.name)).toEqual(['right']);
	expect((await photo(admin.request, merged.a.id)).deleted_at).toBeNull();
	expect(await isOpen(x, y)).toBe(true);
	await page.close();
});

test('a change made since the merge stays, and the trash says which', async () => {
	test.setTimeout(240_000);
	// the other photo's caption is taken, then the keeper's caption is edited
	await merge(merged.b.id, merged.a.id, { caption: 'other', back: 'keep' });
	await edit(merged.b.id, { caption: 'Edited since' });

	const page = await admin.newPage();
	await page.goto('/trash');
	await trashTile(page, merged.a.front.id).getByRole('checkbox').click();
	await bar(page).getByRole('button', { name: m.trash_restore }).click();
	await expect(page.getByText(m.trash_restored.replace('{count}', '1'))).toBeVisible();
	const kept = page.getByTestId('trash-kept');
	await expect(kept).toContainText(
		fill(m.trash_kept_changes, { fields: m.photopage_field_caption })
	);
	await expect(kept.getByRole('link', { name: m.trash_kept_changes_open })).toHaveAttribute(
		'href',
		`/photos/${merged.b.id}`
	);
	expect((await photo(admin.request, merged.b.id)).caption).toBe('Edited since');
	expect(await overflows(page)).toBe(false);
	await page.close();
});

test('"Not a duplicate" asks first, decides a pair, and can be undone', async () => {
	test.setTimeout(240_000);
	const [x, , z] = first;
	const pair = between((await openPairs(admin.request)).items, x, z) as Pair;
	const asked = (page: Page) =>
		page.getByRole('dialog', { name: m.duplicates_not_duplicate_title });

	const page = await admin.newPage();
	await showPair(page, x, z);
	const { count } = await openPairs(admin.request);
	// the key only asks; Enter answers it
	await page.keyboard.press('n');
	await expect(asked(page)).toBeVisible();
	expect(await isOpen(x, z)).toBe(true);
	await page.keyboard.press('Escape');
	await expect(asked(page)).toHaveCount(0);
	expect(await isOpen(x, z)).toBe(true);
	await page.keyboard.press('n');
	await expect(asked(page).getByRole('button', { name: m.duplicates_not_duplicate })).toBeFocused();
	await page.keyboard.press('Enter');
	await decided(x, z);
	await expect(page.getByText(m.duplicates_not_duplicate_done)).toBeVisible();
	await expect(badge(page)).toHaveText(String(count - 1));
	// it cannot be merged
	const refused = await admin.request.post(`/api/v1/duplicates/${pair.a.id}/${pair.b.id}/merge`, {
		headers: HEADERS,
		data: { keep: pair.a.id, versions: { a: pair.a.version, b: pair.b.version }, choices: {} }
	});
	expect(refused.status()).toBe(409);

	// the toast takes it back, and the page is at the pair again
	await page.getByRole('button', { name: m.duplicates_undo }).click();
	await expect.poll(() => isOpen(x, z), { timeout: BACKGROUND }).toBe(true);
	await expect(page.getByText(m.duplicates_reopened)).toBeVisible();
	await expect(badge(page)).toHaveText(String(count));
	await expect
		.poll(async () =>
			[
				await page.getByTestId('pair-a').getAttribute('data-photo'),
				await page.getByTestId('pair-b').getAttribute('data-photo')
			].sort()
		)
		.toEqual([x, z].sort());

	// decided again, this time with the button
	await page.getByTestId('not-duplicate').click();
	await asked(page).getByRole('button', { name: m.duplicates_not_duplicate }).click();
	await decided(x, z);
	// the toast of the first decision may still be there
	await expect(page.getByText(m.duplicates_not_duplicate_done).last()).toBeVisible();

	const [, y, w] = second;
	await showPair(page, y, w);
	await page.getByTestId('not-duplicate').click();
	await asked(page).getByRole('button', { name: m.duplicates_not_duplicate }).click();
	await decided(y, w);
	await page.close();
});

test('a pair that changed under the page: the list reloads and the place is kept', async () => {
	test.setTimeout(240_000);
	const [keeper, other] = second;
	const page = await admin.newPage();
	await showPair(page, keeper, other);
	const number = async () =>
		/\d+/.exec((await page.getByTestId('position').textContent()) ?? '')?.[0];
	const before = await number();

	// somebody else decides the pair
	const decided = await admin.request.post(`/api/v1/duplicates/${keeper}/${other}/not-duplicate`, {
		headers: HEADERS
	});
	expect(decided.status()).toBe(204);
	await page.getByTestId('merge').click();
	const dialog = page.getByRole('dialog', { name: /./ });
	await dialog.getByRole('button', { name: m.duplicates_merge, exact: true }).click();
	await expect(page.getByText(m.error_not_open)).toBeVisible();
	await expect(dialog).toHaveCount(0);
	// the list was loaded again and the page stayed at the same place, on another pair
	await expect
		.poll(async () =>
			[
				await page.getByTestId('pair-a').getAttribute('data-photo'),
				await page.getByTestId('pair-b').getAttribute('data-photo')
			].sort()
		)
		.not.toEqual([keeper, other].sort());
	await expect.poll(number).toBe(before);

	const back = await admin.request.post(`/api/v1/duplicates/${keeper}/${other}/reopen`, {
		headers: HEADERS
	});
	expect(back.status()).toBe(204);
	await page.close();
});

test('a merge that came later has to be undone first, or together', async () => {
	test.setTimeout(240_000);
	// the first photo of the second scan keeps both of its twins
	const [keeper, early, late] = second;
	const front = async (id: string) => (await photo(admin.request, id)).front.id;
	const [earlySide, lateSide] = [await front(early), await front(late)];
	await merge(keeper, early, { back: 'keep' });
	await merge(keeper, late, { back: 'keep' });

	const page = await admin.newPage();
	await page.goto('/trash');
	await trashTile(page, earlySide).getByRole('checkbox').click();
	await bar(page).getByRole('button', { name: m.trash_restore }).click();
	const blocking = page.getByTestId('trash-blocking');
	await expect(blocking).toContainText(m.trash_merged_since);
	await expect(trashTile(page, lateSide).getByTestId('restore-first')).toHaveText(
		m.trash_restore_first
	);
	await expect(trashTile(page, earlySide)).toHaveCount(1);
	expect(await overflows(page)).toBe(false);

	await blocking.getByRole('button', { name: m.trash_merged_since_select }).click();
	await expect(bar(page).getByText(m.select_count.replace('{count}', '2'))).toBeVisible();
	await bar(page).getByRole('button', { name: m.trash_restore }).click();
	await expect(page.getByText(m.trash_restored.replace('{count}', '2'))).toBeVisible();
	await expect(trashTile(page, earlySide)).toHaveCount(0);
	await expect(trashTile(page, lateSide)).toHaveCount(0);
	expect((await photo(admin.request, early)).deleted_at).toBeNull();
	expect((await photo(admin.request, late)).deleted_at).toBeNull();
	expect(await isOpen(keeper, early)).toBe(true);
	expect(await isOpen(keeper, late)).toBe(true);
	await page.close();
});

test('deleting a keeper for good warns that it holds the back of a merged photo', async () => {
	test.setTimeout(240_000);
	const [, other, keeper] = first;
	const side = (await photo(admin.request, keeper)).front.id;
	// the other photo's back moves to the keeper, which then goes to the trash itself
	await merge(keeper, other, { back: 'other' });
	const { version } = await photo(admin.request, keeper);
	const trashed = await admin.request.post('/api/v1/photos/bulk', {
		headers: HEADERS,
		data: { items: [{ photo_id: keeper, version }], set: { trash: true } }
	});
	expect(trashed.ok()).toBe(true);

	const page = await admin.newPage();
	await page.goto('/trash');
	await trashTile(page, side).getByRole('checkbox').click();
	await bar(page).getByRole('button', { name: m.trash_delete }).click();
	const confirm = page.getByRole('dialog', { name: m.trash_delete_title_one });
	await expect(confirm).toContainText(m.trash_delete_merged_back);
	// the photo it went into is in the trash too: no link to it
	const merged = trashTile(page, (await photo(admin.request, other)).front.id);
	await expect(merged.getByTestId('merged-into')).toHaveText(m.trash_merged_into);
	await expect(merged.getByRole('link', { name: m.trash_merged_into })).toHaveCount(0);
	await confirm.getByRole('button', { name: m.check_cancel }).click();
	await expect(trashTile(page, side)).toHaveCount(1);
	expect((await admin.request.get(`/api/v1/photos/${keeper}`)).status()).toBe(200);
	await page.close();
});

test('the "Rescan?" filter and the quality of a scan', async () => {
	test.setTimeout(240_000);
	// the analysis rates every front
	await expect
		.poll(async () => (await photo(admin.request, first[0])).quality?.total ?? null, {
			timeout: 120_000
		})
		.not.toBeNull();
	const page = await admin.newPage();
	await page.goto('/');
	await page.getByLabel(m.filter_rescan).check();
	await expect(page).toHaveURL(/rescan=1/);
	const poor = (await listPhotos(admin.request, '&rescan=true')).length;
	await expect(page.getByTestId('photo-tile')).toHaveCount(Math.min(poor, GRID_PAGE));
	await page.getByLabel(m.filter_rescan).uncheck();
	await expect(page).not.toHaveURL(/rescan/);

	await page.goto(`/photos/${first[0]}#quality`);
	const panel = page.getByTestId('quality-panel');
	await expect(panel.getByRole('heading', { name: m.quality_title })).toBeVisible();
	for (const name of [
		m.quality_sharpness,
		m.quality_exposure,
		m.quality_resolution,
		m.quality_total
	]) {
		await expect(panel.getByRole('meter', { name })).toBeVisible();
	}
	await page.close();

	const seen = await viewer.newPage();
	await seen.goto(`/photos/${first[0]}`);
	await expect(seen.getByTestId('photo-page')).toBeVisible();
	await expect(seen.getByTestId('quality-panel')).toHaveCount(0);
	await seen.goto('/');
	await expect(seen.getByLabel(m.filter_undated)).toBeVisible();
	await expect(seen.getByLabel(m.filter_rescan)).toHaveCount(0);
	await seen.close();
});
