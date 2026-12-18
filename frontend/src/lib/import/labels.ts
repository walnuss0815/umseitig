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
