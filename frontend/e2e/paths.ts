import { tmpdir } from 'node:os';
import { join } from 'node:path';

// Where the e2e servers keep their data: known, so specs can seed a server's database. A server
// start wipes its directory; nothing removes them while the servers run, so they stay in the
// temp directory until the next run.
export const E2E_ROOT = join(tmpdir(), 'umseitig-e2e');
export const serverDir = (port: number | string) => join(E2E_ROOT, String(port));

// Where a server's folder targets write (`UMSEITIG_EXPORT_DIR`, see playwright.config.ts).
export const exportDir = (port: number | string) => join(serverDir(port), 'export');

// For a path inside a shell command.
export const quote = (text: string) => `'${text.replaceAll("'", `'\\''`)}'`;
