import type { LoadOut, SessionOut } from '#lib/api/client.js';
import { m } from '#lib/paraglide/messages.js';

type Message = () => string;

export function sessionStateText(state: 'active' | 'stopping' | 'checking' | 'closed'): string {
	return {
		active: m.session_state_active,
		stopping: m.session_state_stopping,
		checking: m.session_state_checking,
		closed: m.session_state_closed
	}[state]();
}

// Maps a warning code from the API to its plain-words text.
export function warningText(code: string): string {
	const messages = m as unknown as Record<string, Message | undefined>;
	return (messages[`warning_${code}`] ?? m.warning_unknown)();
}

const SHOWN_FILES = 3;

// One line per warning code of a load, with the files it is about ("+N" after the first few).
export function warningLines(load: LoadOut, session: SessionOut): string[] {
	const names = new Map<string, string>();
	for (const side of [
		...session.envelope,
		...load.waiting_backs,
		...load.pairs.flatMap((pair) => [pair.front, pair.back])
	]) {
		if (side) names.set(side.id, side.file_name);
	}
	const groups = new Map<string, Set<string>>();
	for (const { code, side_id, file_id } of load.warnings) {
		const name =
			(side_id && names.get(side_id)) ?? session.failed_files.find((f) => f.id === file_id)?.name;
		const files = groups.get(code) ?? new Set<string>();
		if (name) files.add(name);
		groups.set(code, files);
	}
	return [...groups].map(([code, set]) => {
		if (set.size === 0) return warningText(code);
		const files = [...set];
		const shown = files.slice(0, SHOWN_FILES).join(', ');
		const rest = files.length - SHOWN_FILES;
		return m.warning_files({
			warning: warningText(code),
			files: rest > 0 ? `${shown} ${m.warning_more({ count: rest })}` : shown
		});
	});
}

// Maps a failure code of a file or an import folder to its text. The backend text is only for
// failures that come without a code.
export function failureText(
	code: string | null | undefined,
	fallback: string | null | undefined,
	generic: Message = m.failure_unknown
): string {
	if (!code) return fallback ?? '';
	const messages = m as unknown as Record<string, Message | undefined>;
	return (messages[`failure_${code}`] ?? generic)();
}
