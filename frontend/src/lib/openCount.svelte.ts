// The background changes the numbers (analysis finds pairs, suggestions), so they are asked again now and then.
export const THROTTLE_MS = 60_000;

// A count for a badge of the navigation, throttled on its own; null while unknown.
export function openCount(ask: () => Promise<number | null>) {
	const state = $state<{ open: number | null }>({ open: null });
	let askedAt = -Infinity;
	// Each answer or known number gets a turn; an answer of an earlier turn is dropped.
	let turn = 0;

	return {
		state,
		// Asks the server, unless that happened a minute ago or `force` says the number surely changed.
		refresh: async (force = false) => {
			const now = Date.now();
			if (!force && now - askedAt < THROTTLE_MS) return;
			askedAt = now;
			const mine = ++turn;
			let open: number | null = null;
			try {
				open = await ask();
			} catch {
				// unknown: the badge goes
			}
			if (mine === turn) state.open = open;
		},
		// A page knows the number itself, and it is newer than any answer on its way.
		set: (open: number | null) => {
			turn++;
			askedAt = Date.now();
			state.open = open;
		}
	};
}
