import { POLL_MS } from './runs.js';

// Calls `tick` every `every` ms, except while the tab is hidden; a tick that throws does not stop
// the polling. Returns the function that stops it.
export function startPolling(
	tick: () => Promise<unknown>,
	every = POLL_MS,
	hidden: () => boolean = () => document.hidden
): () => void {
	const timer = setInterval(() => {
		if (!hidden()) void Promise.resolve(tick()).catch(() => undefined);
	}, every);
	return () => clearInterval(timer);
}
