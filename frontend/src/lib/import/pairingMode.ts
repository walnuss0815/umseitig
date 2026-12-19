import type { SessionOut } from '#lib/api/client.js';

export type PairingMode = SessionOut['pairing_mode'];

const KEY = 'umseitig.pairingMode';
const MODES: readonly string[] = ['two_page', 'scan_order', 'fronts_only'] satisfies PairingMode[];

// The last mode a session was started with; the storage may be missing or blocked.
export function loadPairingMode(): PairingMode {
	try {
		const value = localStorage.getItem(KEY);
		if (value && MODES.includes(value)) return value as PairingMode;
	} catch {
		// fall through to the default
	}
	return 'scan_order';
}

export function savePairingMode(mode: PairingMode): void {
	try {
		localStorage.setItem(KEY, mode);
	} catch {
		// remembering is optional
	}
}
