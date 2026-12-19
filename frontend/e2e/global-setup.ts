import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { E2E_ROOT } from './paths';

// Writes the artificial scans of backend/tests/photos/generate.py; the specs read them from SCANS_DIR.
export default function setup() {
	const dir = mkdtempSync(join(tmpdir(), 'umseitig-scans-'));
	execFileSync(
		'uv',
		[
			'run',
			'--locked',
			'--project',
			'../backend',
			'python',
			'../backend/tests/photos/generate.py',
			dir
		],
		{
			stdio: 'inherit'
		}
	);
	process.env.SCANS_DIR = dir;
	return () => {
		rmSync(dir, { recursive: true, force: true });
		rmSync(E2E_ROOT, { recursive: true, force: true });
	};
}
