import type { RunOut } from '#lib/api/client.js';
import { m } from '#lib/paraglide/messages.js';
import { getLocale } from '#lib/paraglide/runtime.js';

// How often a run that is not finished is asked for again.
export const POLL_MS = 2000;

export const isOpen = (run: Pick<RunOut, 'state'>) =>
	run.state === 'waiting' || run.state === 'running';

const FINISHED = ['done', 'already_there', 'skipped', 'failed'];

export const total = (counts: Record<string, number>) =>
	Object.values(counts).reduce((sum, n) => sum + n, 0);

// Items that need no more work.
export const handled = (counts: Record<string, number>) =>
	FINISHED.reduce((sum, state) => sum + (counts[state] ?? 0), 0);

export const formatWhen = (iso: string) =>
	new Intl.DateTimeFormat(getLocale(), { dateStyle: 'medium', timeStyle: 'short' }).format(
		new Date(iso)
	);

export const STATE_LABELS: Record<string, () => string> = {
	waiting: m.export_state_waiting,
	running: m.export_state_running,
	done: m.export_state_done,
	failed: m.export_state_failed
};

export const ITEM_LABELS: Record<string, () => string> = {
	waiting: m.export_item_waiting,
	sent: m.export_item_sent,
	done: m.export_item_done,
	already_there: m.export_item_already_there,
	skipped: m.export_item_skipped,
	failed: m.export_item_failed
};

// "Done: 5, Skipped: 2": the states that have items, in the order of the work.
export function countsText(counts: Record<string, number>): string {
	return Object.keys(ITEM_LABELS)
		.filter((state) => (counts[state] ?? 0) > 0)
		.map((state) => `${ITEM_LABELS[state]()}: ${counts[state]}`)
		.join(', ');
}
