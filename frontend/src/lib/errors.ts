import { m } from '#lib/paraglide/messages.js';

type Message = (params: { seconds: string }) => string;

// Maps an API error response ({"detail": "<code>"} or a 422 list) to its localized `error_<code>` text.
export function errorText(error: unknown, response: Response): string {
	const detail = (error as { detail?: unknown } | undefined)?.detail;
	const code = response.status === 422 ? 'validation' : detail;
	const messages = m as unknown as Record<string, Message | undefined>;
	const message = (typeof code === 'string' && messages[`error_${code}`]) || m.error_unknown;
	return message({ seconds: response.headers.get('Retry-After') ?? '' });
}
