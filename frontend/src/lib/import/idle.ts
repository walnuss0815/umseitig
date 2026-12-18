export const IDLE_MINUTES = 30;

// Ask once per idle period: `asked` is reset by the caller when a new file arrives.
// A session that never got a file counts from its start.
export function shouldAskToStop(
	lastFileAt: Date | null,
	startedAt: Date,
	now: Date,
	asked: boolean
): boolean {
	if (asked) return false;
	return now.getTime() - (lastFileAt ?? startedAt).getTime() >= IDLE_MINUTES * 60_000;
}
