import { defineConfig, devices } from '@playwright/test';
import { quote, serverDir } from './e2e/paths';

// One backend per locale project, each on a fresh data directory (see e2e/paths.ts), so both start
// at first-run setup.
// E2E_PORT_BASE moves both ports (base and base + 1), so two checkouts can run e2e side by side.
const portBase = Number(process.env.E2E_PORT_BASE ?? 8765);
if (!Number.isInteger(portBase) || portBase < 1024) {
	throw new Error(
		`E2E_PORT_BASE must be an integer of at least 1024, got ${process.env.E2E_PORT_BASE}`
	);
}
const locales = [
	{ name: 'en', locale: 'en-US', port: portBase },
	{ name: 'de', locale: 'de-DE', port: portBase + 1 }
];

// These build on the library the earlier specs leave and need a server that is set up already;
// the auth spec needs one that is not, so they run in a project of their own, after the first.
const LIBRARY = ['**/albums.spec.ts', '**/trash.spec.ts'];
// The photo page spec imports photos of its own and runs last, so that it leaves the others' counts alone.
const PHOTO = '**/photo.spec.ts';
// The places spec builds on the photos of the photo page spec and puts their places back; it runs after it.
const PLACES = '**/places.spec.ts';
// The export spec imports an album of its own and sends it out; it runs after the others for the same reason.
const EXPORT = '**/export.spec.ts';
// The duplicates spec merges and restores photos of the whole library and runs after all others.
const DUPLICATES = '**/duplicates.spec.ts';
// The review spec seeds photos with suggestions and reviews them; it runs last for the same reason.
const REVIEW = '**/review.spec.ts';
// The accessibility spec looks at every page of the library the others leave, so it runs last of all.
const A11Y = '**/a11y.spec.ts';

export default defineConfig({
	testDir: 'e2e',
	testMatch: '**/*.spec.ts',
	globalSetup: './e2e/global-setup.ts',
	forbidOnly: !!process.env.CI,
	// Specs build on the data of earlier ones (photos.spec seeds once and edits it), so a retried test
	// would find changed data: failures are not retried.
	retries: 0,
	// The specs of one project share one server and build on each other's data.
	workers: 1,
	reporter: process.env.CI ? 'github' : 'list',
	use: { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 800 } },
	projects: locales.flatMap(({ name, locale, port }) => {
		const use = { locale, baseURL: `http://localhost:${port}` };
		return [
			{ name, use, testIgnore: [...LIBRARY, PHOTO, PLACES, EXPORT, DUPLICATES, REVIEW, A11Y] },
			{ name: `${name}-library`, use, testMatch: LIBRARY, dependencies: [name] },
			{ name: `${name}-photo`, use, testMatch: [PHOTO, PLACES], dependencies: [`${name}-library`] },
			{ name: `${name}-export`, use, testMatch: EXPORT, dependencies: [`${name}-photo`] },
			{ name: `${name}-duplicates`, use, testMatch: DUPLICATES, dependencies: [`${name}-export`] },
			{ name: `${name}-review`, use, testMatch: REVIEW, dependencies: [`${name}-duplicates`] },
			{ name: `${name}-a11y`, use, testMatch: A11Y, dependencies: [`${name}-review`] }
		];
	}),
	webServer: locales.map(({ port }) => ({
		command: `dir=${quote(serverDir(port))}; rm -rf "$dir"; mkdir -p "$dir/data" "$dir/import" "$dir/export"; export UMSEITIG_DATA_DIR="$dir/data" UMSEITIG_IMPORT_DIR="$dir/import" UMSEITIG_EXPORT_DIR="$dir/export"; exec uv run --locked --project ../backend umseitig serve --port ${port}`,
		url: `http://localhost:${port}/health/ready`,
		env: {
			UMSEITIG_SECRET_KEY: 'playwright-secret-key-0123456789abcdef',
			// the folder import of the library specs need not wait for files to settle
			UMSEITIG_STABLE_SECONDS: '0',
			UMSEITIG_STATIC_DIR: 'build'
		}
	}))
});
