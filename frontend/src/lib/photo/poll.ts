// A preview of an edited side appears when the render job is done. Until then the preview route
// answers 404, or 200 with an older version; only the exact version is cached as immutable.
export async function previewReady(url: string): Promise<boolean> {
	try {
		const response = await fetch(url);
		if (!response.ok) return false;
		await response.blob(); // read it all so that the image element finds it in the cache
		return (response.headers.get('Cache-Control') ?? '').includes('immutable');
	} catch {
		return false;
	}
}

// The raw image of a side: 404 `preview_pending` while it is made, `preview_failed` when the render
// failed, which will not change by asking again.
export async function rawReady(url: string): Promise<boolean | 'stop'> {
	try {
		const response = await fetch(url);
		if (response.ok) {
			await response.blob();
			return true;
		}
		const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
		return body?.detail === 'preview_failed' ? 'stop' : false;
	} catch {
		return false;
	}
}

const sleep = (ms: number, signal: AbortSignal) =>
	new Promise<void>((done) => {
		const timer = setTimeout(done, ms);
		signal.addEventListener(
			'abort',
			() => {
				clearTimeout(timer);
				done();
			},
			{ once: true }
		);
	});

// Asks until `check` says yes: true then, false after `tries` answers, when `check` says 'stop' or
// when `signal` aborts.
export async function waitUntil(
	check: () => Promise<boolean | 'stop'>,
	signal: AbortSignal,
	{ tries = 60, delay = 1000 } = {}
): Promise<boolean> {
	for (let n = 0; n < tries; n++) {
		if (signal.aborted) return false;
		const answer = await check();
		if (answer === 'stop') return false;
		if (answer) return !signal.aborted;
		await sleep(delay, signal);
	}
	return false;
}
