import { execFileSync } from 'node:child_process';
import { join } from 'node:path';
import { expect, test, type BrowserContext, type Page } from '@playwright/test';
import {
	HEADERS,
	PHONE,
	adminContext,
	expectAccessible,
	messagesOf,
	openNav,
	userContext,
	type Messages
} from './library';
import { serverDir } from './paths';

// The backend cannot reach a model here: backend/scripts/seed_review.py inserts the readings and
// suggestions a model would have made. The photos have no originals, only previews.
const COUNT = 30;
const DESKTOP = { width: 1280, height: 800 };

test.describe.configure({ mode: 'serial' });
test.setTimeout(240_000);

let m: Messages;
let admin: BrowserContext;
let editor: BrowserContext;
let viewer: BrowserContext;
let ids: Record<string, string>;

const fill = (template: string, values: Record<string, string | number>) =>
	Object.entries(values).reduce(
		(text, [key, value]) => text.replace(`{${key}}`, String(value)),
		template
	);
const progress = (p: Page, done: number, total: number) =>
	expect(p.getByTestId('review-progress')).toHaveText(fill(m.review_progress, { done, total }));
// a key pressed while a decision is still being saved is dropped on purpose
const idle = (p: Page) => expect(p.getByTestId('review')).toHaveAttribute('aria-busy', 'false');
const progressText = async (p: Page) => {
	const text = (await p.getByTestId('review-progress').textContent()) ?? '';
	return Number(/\d+/.exec(text)?.[0]);
};
// While a preview renders, review-front/-back are placeholders that the loaded image replaces:
// measure only after both images are there.
const imagesLoaded = async (p: Page) => {
	for (const side of ['review-front', 'review-back'])
		await expect
			.poll(() =>
				p
					.locator(`img[data-testid="${side}"]`)
					.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)
					.catch(() => false)
			)
			.toBe(true);
};
const overflows = (p: Page) =>
	p.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);

type Suggestion = { id: string; field: string; state: string; origin: string };
async function suggestions(album: string, state = 'open') {
	const response = await editor.request.get(
		`/api/v1/suggestions?album_id=${ids[album]}&state=${state}&limit=1000`
	);
	return (await response.json()) as Suggestion[];
}

test.beforeAll(async ({ browser }, testInfo) => {
	m = messagesOf(testInfo);
	admin = await adminContext(browser, testInfo);
	const port = new URL(testInfo.project.use.baseURL ?? '').port;
	execFileSync(
		'uv',
		[
			'run',
			'--locked',
			'--project',
			'../backend',
			'python',
			'../backend/scripts/seed_review.py',
			join(serverDir(port), 'data'),
			String(COUNT)
		],
		{ stdio: 'inherit' }
	);
	editor = await userContext(browser, testInfo, admin, 'revieweditor', 'editor');
	viewer = await userContext(browser, testInfo, admin, 'reviewviewer', 'viewer');
	const albums = (await (await admin.request.get('/api/v1/albums')).json()) as {
		id: string;
		name: string;
	}[];
	ids = Object.fromEntries(albums.map((album) => [album.name, album.id]));
});

test.afterAll(async () => {
	await Promise.all([admin, editor, viewer].map((context) => context.close()));
});

test('the open suggestions filter lists the photos and starts the review', async () => {
	const page = await editor.newPage();
	await page.goto('/');
	await page.getByLabel(m.filter_open_suggestions).check();
	await expect(page).toHaveURL(/open_suggestions=1/);
	await expect(page.getByTestId('photo-tile')).toHaveCount(COUNT + 4);
	await expect(page.getByTestId('start-review')).toHaveAttribute('href', '/review');

	// the phone bar: Photos, Albums, Review with its badge, and More
	const bar = page.getByRole('navigation', { name: m.nav_main });
	await expect(bar.getByRole('link')).toHaveText([
		m.nav_photos,
		m.nav_albums,
		new RegExp(m.nav_review)
	]);
	await expect(page.getByTestId('nav-badge-review').last().locator('[aria-hidden]')).toHaveText(
		String(COUNT + 4)
	);
	await bar.getByRole('button', { name: new RegExp('^' + m.nav_more) }).click();
	for (const name of [
		m.nav_tags,
		m.nav_places,
		m.nav_import,
		m.nav_exports,
		m.nav_duplicates,
		m.nav_trash,
		m.nav_settings
	])
		await expect(page.getByRole('menuitem', { name: new RegExp('^' + name) })).toBeVisible();
	await page.keyboard.press('Escape');
	await bar.getByRole('link', { name: new RegExp(m.nav_review) }).click();
	await expect(page).toHaveURL(/\/review$/);
	await expect(bar.getByRole('link', { name: new RegExp(m.nav_review) })).toHaveAttribute(
		'aria-current',
		'page'
	);
	await page.close();

	// viewers see accepted values only: no review
	const other = await viewer.newPage();
	const counted: string[] = [];
	other.on('request', (request) => {
		if (request.url().includes('/suggestions/count')) counted.push(request.url());
	});
	await other.goto(`/review?album=${ids['Review album']}`);
	await expect(other.getByTestId('review')).toHaveCount(0);
	await expect(other.getByRole('heading', { name: m.photos_title })).toBeVisible();
	await expect(other.getByRole('link', { name: m.nav_review })).toHaveCount(0);
	await other
		.getByRole('navigation', { name: m.nav_main })
		.getByRole('button', { name: new RegExp('^' + m.nav_more) })
		.click();
	await expect(other.getByRole('menuitem')).toHaveText([m.nav_tags, m.nav_places, m.nav_settings]);
	await other.keyboard.press('Escape');
	await openNav(other, m, m.nav_tags);
	await expect(other).toHaveURL(/\/tags$/);
	await expect(other.getByRole('row').nth(1)).toBeVisible();
	await expect(other.getByRole('button', { name: new RegExp(m.tags_rename) })).toHaveCount(0);
	expect(counted).toEqual([]);
	await other.close();
});

test('the review shows its first photo before the later pages of the queue arrive', async () => {
	const page = await editor.newPage();
	let release!: () => void;
	const gate = new Promise<void>((resolve) => (release = resolve));
	let held = 0;
	// the grid order in two pages: the first photo, then the others once `release` is called
	await page.route(/\/api\/v1\/photos\?.*open_suggestions=true/, async (route) => {
		const url = new URL(route.request().url());
		const cursor = url.searchParams.get('cursor');
		url.searchParams.delete('cursor');
		const all = (await (await route.fetch({ url: url.toString() })).json()) as {
			items: unknown[];
		};
		if (cursor) {
			held++;
			await gate;
			return route.fulfill({ json: { items: all.items.slice(1), next_cursor: null } });
		}
		return route.fulfill({ json: { items: all.items.slice(0, 1), next_cursor: 'rest' } });
	});
	await page.goto('/review');
	await expect(page.getByTestId('review-position')).toBeVisible();
	await expect(page.getByTestId('review-front')).toBeVisible();
	expect(held).toBe(1);
	await expect(page.getByTestId('review-finished')).toHaveCount(0);
	release();
	await progress(page, 0, COUNT + 4);
	await page.close();
});

test('a later page that fails leaves a notice, keeps the place and is retried', async () => {
	const page = await editor.newPage();
	let failing = true;
	await page.route(/\/api\/v1\/photos\?.*open_suggestions=true/, async (route) => {
		const url = new URL(route.request().url());
		const cursor = url.searchParams.get('cursor');
		if (cursor && failing) return route.fulfill({ status: 500, json: { detail: 'broken' } });
		url.searchParams.delete('cursor');
		const all = (await (await route.fetch({ url: url.toString() })).json()) as {
			items: unknown[];
		};
		return route.fulfill({
			json: cursor
				? { items: all.items.slice(1), next_cursor: null }
				: { items: all.items.slice(0, 1), next_cursor: 'rest' }
		});
	});
	await page.goto('/review');
	const notice = page.getByTestId('review-missing');
	await expect(notice).toBeVisible();
	await expect(notice).toContainText(m.review_pages_missing);
	// the queue stays: no retry panel, and it is not finished
	await expect(page.getByText(m.review_load_failed)).toHaveCount(0);
	await expect(page.getByTestId('review-finished')).toHaveCount(0);
	const front = page.locator('img[data-testid="review-front"]');
	const first = await front.getAttribute('src');
	await page.getByTestId('review-next').click();
	await expect(page.getByTestId('review-position')).toContainText(
		fill(m.review_position, { at: 2, total: COUNT + 4 })
	);
	await expect(front).not.toHaveAttribute('src', first!);
	const src = await front.getAttribute('src');

	failing = false;
	await page.getByTestId('review-missing-retry').click();
	await expect(notice).toHaveCount(0);
	await progress(page, 0, COUNT + 4);
	await expect(front).toHaveAttribute('src', src!);
	await page.close();
});

test('fixed numbers: place is 3 on two photos and in both screens', async () => {
	const page = await editor.newPage();
	await page.setViewportSize(DESKTOP);
	await page.goto(`/review?album=${ids['Review album']}`);
	const row = (field: string) => page.locator(`[data-testid=suggestion][data-field=${field}]`);
	await expect(page.getByTestId('review-position')).toHaveText(m.review_album_entry);
	// grid order: seeded photo 7 (dated 1950) first, then 0, 1, … by scan time
	await page.keyboard.press('j'); // photo 7: date and back text only
	await expect(page.getByTestId('suggestion').locator('kbd')).toHaveText(['2', '4']);
	// 1 (period) and 3 (place) are not here: nothing happens, in particular 1 does not take the
	// first row (the date) as it did when the rows were numbered by position
	await page.keyboard.press('1');
	await page.keyboard.press('3');
	await idle(page);
	await expect(page.getByTestId('suggestion')).toHaveCount(2);
	await page.keyboard.press('j'); // photo 0: date, back text, names, place, caption, front rotation
	await expect(row('place').locator('kbd')).toHaveText('3');
	await expect(row('names').locator('kbd')).toHaveText('5');
	await expect(row('rotation').locator('kbd')).toHaveText('8');
	await expect(page.getByTestId('suggestion').locator('kbd')).toHaveText([
		'2',
		'3',
		'4',
		'5',
		'6',
		'8'
	]);
	await page.keyboard.press('j'); // photo 1: date, back text, place; no names
	await expect(page.getByTestId('suggestion').locator('kbd')).toHaveText(['2', '3', '4']);
	await page.keyboard.press('1'); // no period: the date in the first row stays
	await page.keyboard.press('5');
	await idle(page);
	await expect(page.getByTestId('suggestion')).toHaveCount(3);
	await expect(page.getByTestId('suggestion').locator('kbd')).toHaveText(['2', '3', '4']);
	await progress(page, 0, COUNT + 1);
	// the same photo in the editor
	const listed = (await (
		await editor.request.get(`/api/v1/photos?album_id=${ids['Review album']}&limit=3`)
	).json()) as { items: { id: string }[] };
	await page.goto(`/photos/${listed.items[2].id}`);
	await expect(page.locator('[data-testid=field-suggestion][data-field=place] kbd')).toHaveText(
		'3'
	);
	await page.close();
});

test('Create place in a review row keeps digits and Escape inside its dialog', async () => {
	const page = await editor.newPage();
	await page.setViewportSize(DESKTOP);
	await page.goto(`/review?album=${ids['Review album']}`);
	await expect(page.getByTestId('review-position')).toHaveText(m.review_album_entry);
	await page.keyboard.press('j'); // photo 7
	await page.keyboard.press('j'); // photo 0, with a place suggestion
	const open = (await suggestions('Review album')).length;
	const row = page.locator('[data-testid=suggestion][data-field=place]');
	await row.getByTestId('edit').click();
	await row.getByLabel(m.photopage_place_name, { exact: true }).fill('Zzyx');
	await page.getByRole('option', { name: m.places_create_typed.replace('{name}', 'Zzyx') }).click();
	const dialog = page.getByRole('dialog');
	const name = dialog.getByLabel(m.places_name, { exact: true });
	await name.press('3'); // 3 accepts a place outside the dialog
	await expect(name).toHaveValue('Zzyx3');
	await page.keyboard.press('Escape');
	await expect(dialog).toHaveCount(0);
	await expect(page.getByTestId('review')).toBeVisible();
	await expect(row.getByLabel(m.photopage_place_name, { exact: true })).toHaveValue('Zzyx');
	await idle(page);
	expect(await suggestions('Review album')).toHaveLength(open);
	expect(await (await editor.request.get('/api/v1/custom-places')).json()).not.toContainEqual(
		expect.objectContaining({ name: 'Zzyx3' })
	);
	await page.close();
});

test('the photo page and the review fit 1024×720 with the most suggestions', async () => {
	const page = await editor.newPage();
	const fits = () =>
		page.evaluate(() => document.scrollingElement!.scrollHeight <= window.innerHeight);
	for (const size of [DESKTOP, { width: 1024, height: 720 }]) {
		await page.setViewportSize(size);
		await page.goto(`/review?album=${ids['Review album']}`);
		await progress(page, 0, COUNT + 1);
		await page.keyboard.press('j'); // seeded photo 7 comes first in grid order
		await page.keyboard.press('j'); // photo 0: six suggestions, four place candidates
		await expect(page.getByTestId('rotation-preview')).toBeVisible();
		await imagesLoaded(page);
		expect(await fits(), `review ${size.width}`).toBe(true);
		const first = page.getByTestId('suggestion').first();
		for (const id of ['accept', 'edit', 'ignore'])
			await expect(first.getByTestId(id)).toBeInViewport({ ratio: 1 });
		for (const id of ['accept-all', 'ignore-all', 'review-previous', 'review-next', 'show-keys'])
			await expect(page.getByTestId(id)).toBeInViewport({ ratio: 1 });
		// the list scrolls by itself, the page does not
		await page.getByTestId('suggestion').last().scrollIntoViewIfNeeded();
		await expect(page.getByTestId('suggestion').last().getByTestId('accept')).toBeInViewport();
		expect(await page.evaluate(() => window.scrollY)).toBe(0);
		const list = page.getByRole('list', { name: m.review_suggestions });
		expect(await list.evaluate((el) => el.scrollTop), `scrolled ${size.width}`).toBeGreaterThan(0);
		const front = (await page.getByTestId('review-front').boundingBox())!;
		const back = (await page.getByTestId('review-back').boundingBox())!;
		expect(back.y).toBeGreaterThanOrEqual(front.y + front.height - 1);
		const preview = (await page.getByTestId('rotation-preview').boundingBox())!;
		expect(preview.width).toBeLessThanOrEqual(96);
		// the next photo starts at the top of its list
		await page.keyboard.press('j');
		await expect(page.getByTestId('review-position')).toHaveText(
			fill(m.review_position, { at: 4, total: COUNT + 1 })
		);
		expect(await list.evaluate((el) => el.scrollTop)).toBe(0);
		// the same photo in the editor
		const listed = (await (
			await editor.request.get(`/api/v1/photos?album_id=${ids['Review album']}&limit=2`)
		).json()) as { items: { id: string }[] };
		await page.goto(`/photos/${listed.items[1].id}`);
		await expect(page.getByTestId('field-suggestion').first()).toBeVisible();
		expect(await fits(), `photo ${size.width}`).toBe(true);
		await expect(page.getByTestId('save')).toBeInViewport({ ratio: 1 });
		// the front's rotation suggestion sits in the front's cell and fits with it
		const turn = page.locator('[data-testid=field-suggestion][data-field=rotation]');
		await expect(turn.locator('kbd')).toHaveText('8');
		await expect(turn.getByTestId('field-accept')).toBeInViewport({ ratio: 1 });
		await expect(page.getByTestId('front-preview')).toBeInViewport();
		// cropping the front: its buttons stay in reach (the left column may scroll)
		await page.getByTestId('front-card').getByRole('button', { name: m.photopage_crop }).click();
		for (const name of [m.photopage_crop_save, m.photopage_crop_reset, m.photopage_crop_cancel])
			await expect(
				page.getByTestId('front-card').getByRole('button', { name, exact: true })
			).toBeInViewport({ ratio: 1 });
		await page
			.getByTestId('front-card')
			.getByRole('button', { name: m.photopage_crop_cancel, exact: true })
			.click();
	}
	await page.close();
});

test('a custom place chosen among the candidates adds its coordinates and keeps the name', async () => {
	const page = await editor.newPage();
	await page.setViewportSize(DESKTOP);
	await page.goto(`/review?album=${ids['Review album']}`);
	await expect(page.getByTestId('review-position')).toHaveText(m.review_album_entry);
	await page.keyboard.press('j'); // photo 7: date and back text only
	await page.keyboard.press('j'); // photo 0: the place has four candidates, one of them custom
	const row = page.locator('[data-testid=suggestion][data-field=place]');
	await row.getByRole('radio', { name: 'Neustadt', exact: true }).check();
	const accepted = page.waitForResponse(
		(response) => response.url().includes('/accept') && response.request().method() === 'POST'
	);
	await row.getByTestId('accept').click();
	const { photo_id } = (await (await accepted).json()) as { photo_id: string };
	expect(await (await editor.request.get(`/api/v1/photos/${photo_id}`)).json()).toMatchObject({
		place_name: 'Neustadt',
		latitude: 40.5,
		longitude: 8.25
	});
	await page.close();
});

// eslint-disable-next-line no-empty-pattern -- Playwright wants a destructured first argument
test('an album of 30 photos is reviewed with the keyboard only', async ({}, testInfo) => {
	const page = await editor.newPage();
	await page.setViewportSize(DESKTOP);
	await page.goto(`/albums/${ids['Review album']}`);
	await expect(
		page.getByText(fill(m.album_counts, { photos: COUNT, dated: 1, reviewed: 0 }), { exact: false })
	).toBeVisible();
	await page.goto(`/review?album=${ids['Review album']}`);

	// the envelope's notes for the album come first, then the photos
	const total = COUNT + 1;
	await expect(page.getByTestId('review')).toBeVisible();
	await progress(page, 0, total);
	await expect(page.getByTestId('review-position')).toHaveText(m.review_album_entry);
	await expect(page.getByTestId('suggestion-value')).toHaveText('From the envelope: for Oma');
	await expectAccessible(page, testInfo, 'review card with open suggestions');

	// the help lists the keys
	await page.keyboard.press('Shift+?');
	await expect(page.getByTestId('key-help')).toContainText('J');
	await expectAccessible(page, testInfo, 'review key help');
	await page.keyboard.press('Shift+?'); // the same key closes it
	await expect(page.getByTestId('key-help')).toHaveCount(0);
	await page.keyboard.press('Shift+?');
	await expect(page.getByTestId('key-help')).toBeVisible();
	await page.keyboard.press('Escape');
	await expect(page.getByTestId('key-help')).toHaveCount(0);

	await page.keyboard.press('a');
	await progress(page, 1, total);

	// Accept all leaves a suggestion over a value a person set open: the photo whose date was
	// set by hand. Number 2 (its date) takes that one on purpose.
	let confirmed = 0;
	for (let done = 1; done < total; done++) {
		await idle(page);
		await expect(page.getByTestId('review-front')).toBeVisible();
		await page.keyboard.press('a');
		await idle(page);
		const over = page.getByTestId('over-confirmed');
		const which = page.locator('[data-testid=suggestion][data-field=place]').getByRole('radio');
		await expect
			.poll(
				async () =>
					(await over.count()) > 0 ||
					(await which.count()) > 0 ||
					(await progressText(page)) === done + 1
			)
			.toBe(true);
		if ((await over.count()) > 0) {
			confirmed++;
			await expect(over).toContainText('1950');
			await progress(page, done, total);
			await idle(page);
			await page.keyboard.press('2');
			await idle(page);
		}
		// Accept all never takes a "Which place?": its own accept does
		if ((await progressText(page)) !== done + 1 && (await which.count()) > 0) {
			await expect(page.getByTestId('suggestion')).toHaveCount(1);
			await progress(page, done, total);
			await page.keyboard.press('3');
		}
		await progress(page, done + 1, total);
	}
	expect(confirmed).toBe(1);
	await expect(page.getByTestId('review-finished')).toBeVisible();
	expect(await suggestions('Review album')).toEqual([]);

	// the saved values: dates, back text and names are the suggested ones; nothing was typed
	const response = await editor.request.get(
		`/api/v1/photos?album_id=${ids['Review album']}&limit=100`
	);
	const items = ((await response.json()) as { items: { date_value: string | null }[] }).items;
	expect(items).toHaveLength(COUNT);
	expect(items.every((item) => item.date_value !== null)).toBe(true);
	await page.close();
});

test('the album shows its progress after the review', async () => {
	const page = await editor.newPage();
	await page.setViewportSize(DESKTOP);
	await page.goto(`/albums/${ids['Review album']}`);
	await expect(
		page.getByText(fill(m.album_counts, { photos: COUNT, dated: COUNT, reviewed: COUNT }), {
			exact: false
		})
	).toBeVisible();
	await page.goto(`/?open_suggestions=1&album_id=${ids['Review album']}`);
	await expect(page.getByText(m.photos_none_match)).toBeVisible();
	await page.close();
});

test('on a phone the buttons decide and a swipe only moves', async () => {
	const page = await editor.newPage();
	await page.setViewportSize(PHONE);
	await page.goto(`/review?album=${ids['Phone album']}`);
	const total = 5; // the envelope's notes and four photos
	await progress(page, 0, total);
	const before = (await suggestions('Phone album')).length;

	// accept the album's notes with the button, then look at a photo
	await page.getByTestId('accept').first().click();
	await progress(page, 1, total);
	await imagesLoaded(page);

	// front above back, no sideways scrolling, targets of 44 px
	const front = (await page.getByTestId('review-front').boundingBox())!;
	const back = (await page.getByTestId('review-back').boundingBox())!;
	expect(back.y).toBeGreaterThan(front.y + front.height - 1);
	expect(await overflows(page)).toBe(false);
	for (const button of await page.getByTestId('accept').all()) {
		expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(44);
	}
	for (const name of ['accept-all', 'ignore-all', 'review-next']) {
		expect((await page.getByTestId(name).boundingBox())!.height).toBeGreaterThanOrEqual(44);
	}

	// a swipe left goes to the next photo, a swipe right comes back; nothing is saved
	const open = (await suggestions('Phone album')).length;
	const images = page.getByTestId('review-images');
	const swipe = async (from: number, to: number) => {
		const init = { pointerType: 'touch', pointerId: 7, bubbles: true, isPrimary: true };
		await images.dispatchEvent('pointerdown', { ...init, clientX: from, clientY: 300 });
		await images.dispatchEvent('pointerup', { ...init, clientX: to, clientY: 305 });
	};
	const position = (at: number) => fill(m.review_position, { at, total: total });
	await expect(page.getByTestId('review-position')).toHaveText(position(2));
	await swipe(300, 100);
	await expect(page.getByTestId('review-position')).toHaveText(position(3));
	await swipe(100, 300);
	await expect(page.getByTestId('review-position')).toHaveText(position(2));
	// a short move and a vertical one do nothing
	await swipe(200, 170);
	await expect(page.getByTestId('review-position')).toHaveText(position(2));
	expect((await suggestions('Phone album')).length).toBe(open);
	expect(open).toBe(before - 1);

	// the buttons: ignore one field, accept another, then accept all
	const first = (await page.getByTestId('suggestion').first().getAttribute('data-field'))!;
	await page.getByTestId('ignore').first().click();
	await expect(page.getByTestId('review-notice')).toContainText(':');
	await expect(page.getByTestId('suggestion').first()).not.toHaveAttribute('data-field', first);
	await page.getByTestId('accept').first().click();
	await page.getByTestId('accept-all').click();
	await progress(page, 2, total);
	expect((await suggestions('Phone album', 'ignored')).map((s) => s.field)).toContain(first);

	// the last photo was done, so the review went on to the next one
	await expect(page.getByTestId('review-position')).toHaveText(position(3));
	await page.close();
});

test('the album period is applied to the undated photos in one step', async () => {
	// the four photos are undated: a person ignores the dates the readings gave, the period dates them
	const album = (await (
		await editor.request.get(`/api/v1/albums/${ids['Phone album']}`)
	).json()) as {
		version: number;
	};
	for (const s of await suggestions('Phone album')) {
		if (s.field !== 'date') continue;
		const answer = await editor.request.post(`/api/v1/suggestions/${s.id}/ignore`, {
			headers: HEADERS
		});
		expect(answer.ok()).toBe(true);
	}
	const patched = await editor.request.patch(`/api/v1/albums/${ids['Phone album']}`, {
		headers: HEADERS,
		data: { version: album.version, period_text: 'Sommer 1974' }
	});
	expect(patched.ok()).toBe(true);
	// the new period makes the server work out the suggestions of the photos again: each photo
	// then has the period as a date suggestion of its own, and the dates a person ignored before
	// the change stay ignored instead of coming back
	const dates = async (state: string, origin: string) =>
		(await suggestions('Phone album', state)).filter(
			(s) => s.field === 'date' && s.origin === origin
		);
	await expect
		.poll(async () => (await dates('open', 'album_period')).length, { timeout: 60_000 })
		.toBe(4);
	expect(await dates('open', 'model')).toHaveLength(0);
	expect(await dates('ignored', 'model')).toHaveLength(4);

	const page = await editor.newPage();
	await page.setViewportSize(DESKTOP);
	await page.goto(`/albums/${ids['Phone album']}`);
	await page.getByTestId('apply-period').click();
	await page.getByRole('dialog').getByRole('button', { name: m.review_period_confirm }).click();
	await expect(page.getByText(fill(m.review_period_applied, { count: 4 }))).toBeVisible();
	const response = await editor.request.get(
		`/api/v1/photos?album_id=${ids['Phone album']}&limit=100`
	);
	const items = (
		(await response.json()) as {
			items: { date_value: string | null; date_approximate: boolean }[];
		}
	).items;
	expect(items.every((item) => item.date_value !== null)).toBe(true);
	expect(items.filter((item) => item.date_approximate)).toHaveLength(4);
	await page.close();
});

test('automatic dates are marked, filterable and undone one by one', async () => {
	const page = await editor.newPage();
	await page.setViewportSize(DESKTOP);
	await page.goto('/');
	await page.getByLabel(m.filter_auto_dates).check();
	await expect(page).toHaveURL(/auto_dates=1/);
	const tiles = page.getByTestId('photo-tile');
	await expect(tiles).toHaveCount(3);
	await expect(page.getByTestId('auto-date-badge')).toHaveCount(3);

	await tiles.first().getByRole('link').click();
	await expect(page.getByTestId('auto-mark')).toBeVisible();
	await page.getByTestId('auto-undo').click();
	await expect(page.getByTestId('auto-mark')).toHaveCount(0);
	// the undone date is a suggestion again, not saved
	await expect(page.getByTestId('field-suggestion').filter({ hasText: '1975' })).toBeVisible();
	await page.goto('/?auto_dates=1');
	await expect(page.getByTestId('photo-tile')).toHaveCount(2);

	// the whole album at once
	await page.goto(`/albums/${ids['Auto album']}`);
	await page.getByTestId('undo-auto').click();
	await page.getByRole('dialog').getByRole('button', { name: m.ai_undo_auto }).click();
	await expect(page.getByText(fill(m.ai_undo_done, { count: 2 }))).toBeVisible();
	await page.goto('/?auto_dates=1');
	await expect(page.getByText(m.photos_none_match)).toBeVisible();
	await page.close();
});

test('suggestions of a photo are decided on the photo page', async () => {
	const open = (await (
		await editor.request.get(`/api/v1/suggestions?album_id=${ids['Auto album']}&limit=10`)
	).json()) as { photo_id: string }[];
	const page = await editor.newPage();
	await page.setViewportSize(DESKTOP);
	await page.goto(`/photos/${open[0].photo_id}`);
	const badge = page.getByTestId('field-suggestion').first();
	await expect(badge).toBeVisible();
	await badge.getByTestId('field-accept').click();
	await expect(page.getByTestId('field-suggestion')).toHaveCount(0);
	await expect(page.getByLabel(m.photopage_field_date, { exact: true })).not.toHaveValue('');
	await page.close();
});

test('a suggestion on the photo page is accepted with its number key', async () => {
	const open = (await (
		await editor.request.get(`/api/v1/suggestions?album_id=${ids['Auto album']}&limit=10`)
	).json()) as { photo_id: string }[];
	expect(open.length).toBeGreaterThan(0);
	const photoId = open[0].photo_id;
	const page = await editor.newPage();
	await page.setViewportSize(DESKTOP);
	await page.goto(`/photos/${photoId}`);
	const suggestions = page.getByTestId('field-suggestion');
	await expect(suggestions.first()).toBeVisible();
	const count = await suggestions.count();
	await expect(suggestions.first().locator('kbd')).toHaveText('2');
	await expect(suggestions.first().getByTestId('field-accept')).toHaveAttribute(
		'aria-keyshortcuts',
		'2'
	);
	await page.locator('body').press('2');
	await expect(suggestions).toHaveCount(count - 1);
	await page.close();

	// a viewer sees no suggestions, no numbers, and 1 does nothing
	const other = await viewer.newPage();
	await other.goto(`/photos/${photoId}`);
	await expect(other.getByTestId('photo-page')).toBeVisible();
	await expect(other.locator('kbd')).toHaveCount(0);
	await other.keyboard.press('1');
	await expect(other.getByTestId('photo-page')).toBeVisible();
	await other.close();
});

test('a turn followed by a suggestion key is saved', async () => {
	const open = (await (
		await editor.request.get(`/api/v1/suggestions?album_id=${ids['Auto album']}&limit=10`)
	).json()) as { photo_id: string }[];
	const photoId = open[0].photo_id;
	const rotationOf = async () =>
		(
			(await (await editor.request.get(`/api/v1/photos/${photoId}`)).json()) as {
				front: { rotation: number };
			}
		).front.rotation;
	const start = await rotationOf();
	const page = await editor.newPage();
	await page.setViewportSize(DESKTOP);
	await page.goto(`/photos/${photoId}`);
	await expect(page.getByTestId('field-suggestion').first()).toBeVisible();
	const count = await page.getByTestId('field-suggestion').count();
	// the key changes the photo while the turn still waits for its save
	await page.locator('body').press('r');
	await page.locator('body').press('2');
	await expect(page.getByTestId('field-suggestion')).toHaveCount(count - 1);
	await expect.poll(rotationOf, { timeout: 10_000 }).toBe((start + 90) % 360);
	await expect(page.getByText(m.error_version_conflict_side)).toHaveCount(0);
	await page.locator('body').press('Shift+R');
	await expect.poll(rotationOf, { timeout: 10_000 }).toBe(start);
	await page.close();
});

test('deciding on the photo page updates the Review badge at once', async () => {
	const open = (await (await editor.request.get('/api/v1/suggestions?limit=1000')).json()) as {
		photo_id: string;
	}[];
	const page = await editor.newPage();
	await page.setViewportSize(DESKTOP);
	await page.goto(`/photos/${open[open.length - 1].photo_id}`);
	const badge = page.locator('[data-testid="nav-badge-review"]:visible [aria-hidden]');
	const before = Number(await badge.textContent());
	const rows = page.getByTestId('field-suggestion');
	await expect(rows.first()).toBeVisible();
	// the photo leaves the review count with its last open suggestion, without leaving the page
	while ((await rows.count()) > 0) {
		const left = await rows.count();
		await rows.first().getByTestId('field-accept').click();
		await expect(rows).toHaveCount(left - 1);
	}
	await expect(badge).toHaveText(String(before - 1));
	await page.close();
});
