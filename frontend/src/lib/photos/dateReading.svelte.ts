import { api, type ParsedDate } from '#lib/api/client.js';

// The server's reading of a date text as it is typed, asked 300 ms after the last key and dropped
// when the text changes again. Call it while a component is set up. `skip` marks texts that need no
// answer (a saved one). `result` belongs to the current text only; `checking` is true until it
// arrives (or the request failed: the hint is a convenience, saving asks again).
export function readDate(
	text: () => string,
	albumId: () => string | null = () => null,
	skip: (text: string) => boolean = () => false
) {
	let answer = $state<{ for: string; result: ParsedDate } | null>(null);
	let checking = $state(false);

	$effect(() => {
		const typed = text().trim();
		const album = albumId();
		checking = false;
		if (!typed || skip(typed)) return;
		checking = true;
		const controller = new AbortController();
		const timer = setTimeout(() => void ask(), 300);
		async function ask() {
			try {
				const { data } = await api.POST('/dates/parse', {
					body: { text: typed, album_id: album },
					signal: controller.signal
				});
				if (data && !controller.signal.aborted) answer = { for: typed, result: data };
			} catch {
				// no hint
			}
			if (!controller.signal.aborted) checking = false;
		}
		return () => {
			clearTimeout(timer);
			controller.abort();
		};
	});

	return {
		get result() {
			return answer && answer.for === text().trim() ? answer.result : null;
		},
		get checking() {
			return checking;
		}
	};
}
