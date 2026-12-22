import { copyFileSync, mkdirSync, readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import AxeBuilder from '@axe-core/playwright';
import {
	expect,
	test,
	type APIRequestContext,
	type Browser,
	type BrowserContext,
	type Page,
	type TestInfo
} from '@playwright/test';
import { serverDir } from './paths';

export type Messages = Record<string, string>;

const load = (locale: string) =>
	JSON.parse(readFileSync(`messages/${locale}.json`, 'utf8')) as Messages;
const messages = { en: load('en'), de: load('de') };

export const PASSWORD = 'correct-horse-battery';
export const PHONE = { width: 360, height: 740 };
export const HEADERS = { 'X-Umseitig': '1' };

// WCAG 2.2 AA through axe-core; the violations are attached to the test under `label`.
export async function expectAccessible(
	page: Page,
	testInfo: TestInfo,
	label: string
): Promise<void> {
	const { violations } = await new AxeBuilder({ page })
		.withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
		.analyze();
	if (violations.length > 0) {
		await testInfo.attach(label, {
			body: JSON.stringify(violations, null, 2),
			contentType: 'application/json'
		});
	}
	// a short text: a grid can have hundreds of nodes with one cause
	const summary = violations.map((v) => {
		const shown = v.nodes
			.slice(0, 3)
			.map(
				(n) =>
					`${n.target.join(' ')}: ${n.html.slice(0, 160)} ${JSON.stringify(n.any[0]?.data ?? {}).slice(0, 200)}`
			);
		return `${v.id} (${v.nodes.length}): ${shown.join(' | ')}`;
	});
	expect(summary, label).toEqual([]);
}

// A main entry: a link of the visible navigation, else an item of the phone bar's More menu.
export async function openNav(p: Page, m: Messages, name: string): Promise<void> {
	const nav = p.getByRole('navigation', { name: m.nav_main });
	const link = nav.getByRole('link', { name: new RegExp('^' + name) });
	// the button's name ends with the Duplicates badge ("More 6 open"): never exact
	const more = nav.getByRole('button', { name: new RegExp('^' + m.nav_more) });
	await link.or(more).first().waitFor();
	if ((await link.count()) > 0) return link.click();
	await more.click();
	await p.getByRole('menuitem', { name }).click();
}

export const messagesOf = (testInfo: TestInfo): Messages =>
	messages[testInfo.project.use.locale?.startsWith('de') ? 'de' : 'en'];

export const language = (testInfo: TestInfo) =>
	testInfo.project.use.locale?.startsWith('de') ? 'de' : 'en';

// The admin the auth spec created; the first spec to need one sets it up when nobody did yet.
export async function adminContext(browser: Browser, testInfo: TestInfo): Promise<BrowserContext> {
	const { baseURL, locale } = testInfo.project.use;
	const context = await browser.newContext({ baseURL, locale, viewport: PHONE });
	const setup = await context.request.get('/api/v1/setup');
	if (((await setup.json()) as { needed: boolean }).needed) {
		const created = await context.request.post('/api/v1/setup', {
			headers: HEADERS,
			data: {
				username: 'admin',
				display_name: 'Admin',
				language: language(testInfo),
				password: PASSWORD
			}
		});
		expect(created.status()).toBe(201);
	}
	const login = await context.request.post('/api/v1/auth/login', {
		headers: HEADERS,
		data: { username: 'admin', password: PASSWORD }
	});
	expect(login.ok()).toBe(true);
	return context;
}

export async function userContext(
	browser: Browser,
	testInfo: TestInfo,
	admin: BrowserContext,
	username: string,
	role: 'editor' | 'viewer'
): Promise<BrowserContext> {
	const { baseURL, locale } = testInfo.project.use;
	const context = await browser.newContext({ baseURL, locale, viewport: PHONE });
	const created = await admin.request.post('/api/v1/users', {
		headers: HEADERS,
		data: {
			username,
			display_name: username,
			role,
			language: language(testInfo),
			password: PASSWORD
		}
	});
	expect(created.status()).toBe(201);
	const login = await context.request.post('/api/v1/auth/login', {
		headers: HEADERS,
		data: { username, password: PASSWORD }
	});
	expect(login.ok()).toBe(true);
	return context;
}

type Session = {
	id: string;
	state: string;
	pending_files: number;
	envelope: { id: string }[];
	loads: { number: number; waiting_backs: { id: string }[] }[];
};

// A folder import of an envelope and `photos` pairs into a new album, finished and confirmed, with
// the previews rendered. The scans are the generated ones of global-setup.ts.
export async function importAlbum(
	request: APIRequestContext,
	testInfo: TestInfo,
	album: string,
	photos: 2 | 3,
	// one more image than pairs, discarded in the import check: it ends in the trash
	discardLeftover = false
): Promise<{
	albumId: string;
	photoIds: string[];
	frontSideIds: string[];
	envelopeSideId: string;
	// the leftover image that was discarded, if there was one
	discardedSideId: string;
}> {
	test.setTimeout(240_000);
	const port = new URL(testInfo.project.use.baseURL ?? '').port;
	const folder = join(serverDir(port), 'import', 'admin');
	mkdirSync(folder, { recursive: true });
	const scans = process.env.SCANS_DIR ?? '';

	const started = await request.post('/api/v1/sessions', {
		headers: HEADERS,
		data: { album_name: album, pairing_mode: 'scan_order', expects_envelope: true }
	});
	expect(started.status()).toBe(201);
	const { id } = (await started.json()) as { id: string };
	const session = async () => {
		const response = await request.get(`/api/v1/sessions/${id}`);
		return (await response.json()) as Session;
	};

	// scan order: the envelope first, then front and back, front and back, …
	const files = ['crooked-0.jpg', 'front-0.jpg', 'back-0.jpg', 'front-1.png', 'back-1.png'];
	if (photos === 3) files.push('front-2.tif', 'back-2.tif');
	if (discardLeftover) files.push('carrier-0.jpg');
	files.forEach((file, n) =>
		copyFileSync(join(scans, file), join(folder, `s${n}${file.slice(file.lastIndexOf('.'))}`))
	);
	// the import deletes each file once it has read it
	await expect
		.poll(async () => readdirSync(folder).length === 0 && (await session()).pending_files === 0, {
			timeout: 60_000
		})
		.toBe(true);

	const stopped = await request.post(`/api/v1/sessions/${id}/stop`, { headers: HEADERS });
	expect(stopped.ok()).toBe(true);
	// a load without warnings is settled by itself; else it waits in the import check
	await expect
		.poll(async () => ['checking', 'closed'].includes((await session()).state), {
			timeout: 60_000
		})
		.toBe(true);
	let discardedSideId = '';
	if ((await session()).state === 'checking') {
		if (discardLeftover) {
			const waiting = (await session()).loads[0].waiting_backs[0];
			discardedSideId = waiting.id;
			const discarded = await request.post('/api/v1/pairs/discard', {
				headers: HEADERS,
				data: { side_id: waiting.id, photo_id: null, version: null }
			});
			expect(discarded.ok()).toBe(true);
		}
		const confirmed = await request.post('/api/v1/loads/confirm', {
			headers: HEADERS,
			data: { session_id: id, number: 1 }
		});
		expect(confirmed.ok()).toBe(true);
	}
	await expect.poll(async () => (await session()).state, { timeout: 60_000 }).toBe('closed');

	const done = await session();
	const albums = (await (await request.get('/api/v1/albums')).json()) as {
		id: string;
		name: string;
	}[];
	const created = albums.find((a) => a.name === album);
	expect(created).toBeDefined();
	const albumId = created?.id ?? '';
	const listed = await request.get(`/api/v1/photos?album_id=${albumId}&limit=100`);
	const items = ((await listed.json()) as { items: { id: string; front_side_id: string }[] }).items;
	expect(items).toHaveLength(photos);
	const frontSideIds = items.map((item) => item.front_side_id);

	// the worker renders the previews after the import
	for (const side of [done.envelope[0].id, ...frontSideIds]) {
		await expect
			.poll(async () => (await request.get(`/api/v1/sides/${side}/preview/400`)).status(), {
				timeout: 60_000
			})
			.toBe(200);
	}
	return {
		albumId,
		photoIds: items.map((item) => item.id),
		frontSideIds,
		envelopeSideId: done.envelope[0].id,
		discardedSideId
	};
}

export type Listed = { id: string; version: number };

// Every photo the API lists for a filter, page by page.
export async function listPhotos(request: APIRequestContext, filter = ''): Promise<Listed[]> {
	const items: Listed[] = [];
	let cursor = '';
	do {
		const response = await request.get(`/api/v1/photos?limit=500${filter}${cursor}`);
		const page = (await response.json()) as { items: Listed[]; next_cursor: string | null };
		items.push(...page.items);
		cursor = page.next_cursor ? `&cursor=${encodeURIComponent(page.next_cursor)}` : '';
	} while (cursor);
	return items;
}

// The same as text to look in.
export async function listedPhotos(request: APIRequestContext, filter = ''): Promise<string> {
	return JSON.stringify(await listPhotos(request, filter));
}
