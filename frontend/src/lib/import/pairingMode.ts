import type { SessionOut } from '#lib/api/client.js';
import { m } from '#lib/paraglide/messages.js';

export type PairingMode = SessionOut['pairing_mode'];

const KEY = 'umseitig.pairingMode';
const LABELS: Record<PairingMode, () => string> = {
	two_page: m.import_mode_two_page,
	scan_order: m.import_mode_scan_order,
	fronts_only: m.import_mode_fronts_only
};
const MODES: readonly string[] = Object.keys(LABELS);

export const modeOptions = () =>
	(Object.keys(LABELS) as PairingMode[]).map((value) => ({ value, label: LABELS[value]() }));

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
