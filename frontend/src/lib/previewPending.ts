const DELAYS = [500, 1000, 2000, 4000, 8000];
// For the photo page, which waits for a render that may be queued behind others: about a minute.
export const PATIENT_DELAYS = [500, 1000, 2000, 4000, ...Array<number>(6).fill(8000)];

// For a render that was asked for a moment ago (a turn): the picture should swap as soon as it is there.
export const FAST_DELAYS = Array<number>(120).fill(500);

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

type Wait = (ms: number) => Promise<void>;

// Asks with a back-off until `check` says yes (true), or 'stop' when asking again will not help.
// False when it did not say yes after the last delay, on 'stop' or when `signal` aborted.
async function poll(
	check: () => Promise<boolean | 'stop'>,
	signal: AbortSignal | undefined,
	delays: number[],
	wait: Wait
): Promise<boolean> {
	for (const delay of [0, ...delays]) {
		if (delay) await wait(delay);
		if (signal?.aborted) return false;
		const answer = await check();
		if (answer === 'stop') return false;
		if (answer) return !signal?.aborted;
	}
	return false;
}

// A preview URL with `?v=` names its edit version. While that version is still being rendered, the
// server answers with the newest older one (not immutable); once it exists, the answer is
// `immutable`. Asks again with a back-off until that is the case, so the caller can show the
// new image. False when the render did not show up in time or the request was aborted.
export function waitForPreview(
	url: string,
	signal?: AbortSignal,
	delays: number[] = DELAYS,
	wait: Wait = sleep
): Promise<boolean> {
	return poll(
		async () => {
			try {
				// no-cache revalidates, which also replaces the fallback in the HTTP cache
				const response = await fetch(url, { cache: 'no-cache', signal });
				return !!response.ok && !!response.headers.get('cache-control')?.includes('immutable');
			} catch {
				return false;
			}
		},
		signal,
		delays,
		wait
	);
}

// The raw image of a side: 404 `preview_pending` while it is made, `preview_failed` when the render
// failed, which will not change by asking again.
export function waitForRaw(
	url: string,
	signal?: AbortSignal,
	delays: number[] = DELAYS,
	wait: Wait = sleep
): Promise<boolean> {
	return poll(
		async () => {
			try {
				const response = await fetch(url, { signal });
				if (response.ok) {
					await response.blob(); // read it all so that the image element finds it in the cache
					return true;
				}
				const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
				return body?.detail === 'preview_failed' ? 'stop' : false;
			} catch {
				return false;
			}
		},
		signal,
		delays,
		wait
	);
}
