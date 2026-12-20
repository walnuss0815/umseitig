import { api } from '#lib/api/client.js';

// How many pairs wait for a decision, for the badge of the navigation; null while unknown.
export const duplicates = $state<{ open: number | null }>({ open: null });

// The background changes the number (analysis finds pairs), so it is asked again now and then.
export const THROTTLE_MS = 60_000;

let askedAt = -Infinity;
// Each answer or known number gets a turn; an answer of an earlier turn is dropped.
let turn = 0;

// Asks the server, unless that happened a minute ago or `force` says the number surely changed.
export async function refreshOpenCount(force = false) {
	const now = Date.now();
	if (!force && now - askedAt < THROTTLE_MS) return;
	askedAt = now;
	const mine = ++turn;
	let open: number | null = null;
	try {
		const { data } = await api.GET('/duplicates/count');
		open = data?.open_count ?? null;
	} catch {
		// unknown: the badge goes
	}
	if (mine === turn) duplicates.open = open;
}

// The duplicates page knows the number itself, and it is newer than any answer on its way.
export function setOpenCount(open: number | null) {
	turn++;
	askedAt = Date.now();
	duplicates.open = open;
}
