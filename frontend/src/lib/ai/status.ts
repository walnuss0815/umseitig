import { m } from '#lib/paraglide/messages.js';
import { getLocale } from '#lib/paraglide/runtime.js';

// One reader as `GET /ai/status` reports it (the API types it as a free-form object).
export type ReaderStatus = {
	slot: 'reader_1' | 'reader_2';
	configured: boolean;
	enabled?: boolean;
	from_config?: boolean;
	model?: string;
	state: 'off' | 'unreachable' | 'downloading' | 'loading' | 'ready' | 'failed';
	progress?: number | null;
	reachable?: boolean;
	waiting?: boolean;
	next_try_at?: string | null;
	last_seen_at?: string | null;
	last_error?: string | null;
};

export type AiStatus = {
	readers: ReaderStatus[];
	queue: { queued: number; running: number; failed: number };
};

const STATES: Record<ReaderStatus['state'], () => string> = {
	off: () => m.ai_state_off(),
	unreachable: () => m.ai_state_unreachable(),
	downloading: () => m.ai_state_downloading(),
	loading: () => m.ai_state_loading(),
	ready: () => m.ai_state_ready(),
	failed: () => m.ai_state_failed()
};

export const stateText = (state: ReaderStatus['state']) => (STATES[state] ?? STATES.off)();

// The progress as whole percent, or null when the server did not say.
export const percent = (progress: number | null | undefined): number | null =>
	typeof progress === 'number' && progress >= 0 ? Math.min(100, Math.round(progress * 100)) : null;

export const timeText = (iso: string, locale = getLocale()) =>
	new Intl.DateTimeFormat(locale, { dateStyle: 'short', timeStyle: 'short' }).format(new Date(iso));

// Auto-save needs two enabled readers.
export const canAutoSave = (enabledReaders: number) => enabledReaders >= 2;
