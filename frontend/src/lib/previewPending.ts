const DELAYS = [500, 1000, 2000, 4000, 8000];

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

// A preview URL with `?v=` names its edit version. While that version is still being rendered, the
// server answers with the newest older one (not immutable); once it exists, the answer is
// `immutable`. Asks again with a back-off until that is the case, so the caller can show the
// new image. False when the render did not show up in time or the request was aborted.
export async function waitForPreview(
	url: string,
	signal?: AbortSignal,
	delays: number[] = DELAYS,
	wait: (ms: number) => Promise<void> = sleep
): Promise<boolean> {
	for (const delay of [0, ...delays]) {
		if (delay) await wait(delay);
		if (signal?.aborted) return false;
		try {
			// no-cache revalidates, which also replaces the fallback in the HTTP cache
			const response = await fetch(url, { cache: 'no-cache', signal });
			if (response.ok && response.headers.get('cache-control')?.includes('immutable')) {
				return true;
			}
		} catch {
			if (signal?.aborted) return false;
		}
	}
	return false;
}
