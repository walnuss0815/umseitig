import { tmpdir } from 'node:os';
import { join } from 'node:path';

// Where the e2e servers keep their data: known, so specs can seed a server's database.
export const E2E_ROOT = join(tmpdir(), 'umseitig-e2e');
export const serverDir = (port: number | string) => join(E2E_ROOT, String(port));
