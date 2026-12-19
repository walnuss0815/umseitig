import { defineConfig, devices } from '@playwright/test';
import { serverDir } from './e2e/paths';

// One backend per locale project, each on a fresh data directory (see e2e/paths.ts), so both start
// at first-run setup.
const locales = [
	{ name: 'en', locale: 'en-US', port: 8765 },
	{ name: 'de', locale: 'de-DE', port: 8766 }
];

export default defineConfig({
	testDir: 'e2e',
	testMatch: '**/*.spec.ts',
	globalSetup: './e2e/global-setup.ts',
	forbidOnly: !!process.env.CI,
	// The specs of one project share one server and build on each other's data.
	workers: 1,
	reporter: process.env.CI ? 'github' : 'list',
	use: { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 800 } },
	projects: locales.map(({ name, locale, port }) => ({
		name,
		use: { locale, baseURL: `http://localhost:${port}` }
	})),
	webServer: locales.map(({ port }) => ({
		command: `rm -rf ${serverDir(port)}; mkdir -p ${serverDir(port)}/data ${serverDir(port)}/import; export UMSEITIG_DATA_DIR=${serverDir(port)}/data UMSEITIG_IMPORT_DIR=${serverDir(port)}/import; exec uv run --locked --project ../backend umseitig serve --port ${port}`,
		url: `http://localhost:${port}/health/ready`,
		env: {
			UMSEITIG_SECRET_KEY: 'playwright-secret-key-0123456789abcdef',
			UMSEITIG_STATIC_DIR: 'build'
		}
	}))
});
