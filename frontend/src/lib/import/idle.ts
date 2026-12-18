export const IDLE_MINUTES = 30;

// Ask once per idle period: `asked` is reset by the caller when a new file arrives.
export function shouldAskToStop(lastFileAt: Date | null, now: Date, asked: boolean): boolean {
	if (asked || lastFileAt === null) return false;
	return now.getTime() - lastFileAt.getTime() >= IDLE_MINUTES * 60_000;
}
