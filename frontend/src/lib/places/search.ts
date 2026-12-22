import type { Candidate } from '#lib/api/client.js';

export const SEARCH_DELAY_MS = 250;
export const MIN_CHARS = 2;

// Asks `find` once the typing has paused; an answer that a later key has outdated is dropped.
export function createSearch(
	find: (q: string) => Promise<Candidate[]>,
	show: (found: Candidate[]) => void,
	delay = SEARCH_DELAY_MS
): { input(q: string): void; cancel(): void } {
	let timer: ReturnType<typeof setTimeout> | undefined;
	let latest = 0;
	const cancel = () => {
		clearTimeout(timer);
		latest += 1;
	};
	return {
		cancel,
		input(q) {
			cancel();
			const text = q.trim();
			if (text.length < MIN_CHARS) return show([]);
			const mine = latest;
			timer = setTimeout(() => {
				find(text).then(
					(found) => mine === latest && show(found),
					() => mine === latest && show([])
				);
			}, delay);
		}
	};
}
