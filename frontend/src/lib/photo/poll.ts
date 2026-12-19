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

export async function rawReady(url: string): Promise<boolean> {
	try {
		const response = await fetch(url);
		if (response.ok) await response.blob();
		return response.ok;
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

// Asks until `check` says yes: true then, false after `tries` answers or when `signal` aborts.
export async function waitUntil(
	check: () => Promise<boolean>,
	signal: AbortSignal,
	{ tries = 60, delay = 1000 } = {}
): Promise<boolean> {
	for (let n = 0; n < tries; n++) {
		if (signal.aborted) return false;
		if (await check()) return !signal.aborted;
		await sleep(delay, signal);
	}
	return false;
}
