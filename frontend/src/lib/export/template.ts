import { m } from '#lib/paraglide/messages.js';

// Mirrors export/template.py of the backend.
export const PLACEHOLDER_TEXTS = [
	{ name: 'own_description', text: m.export_ph_own_description },
	{ name: 'back_text', text: m.export_ph_back_text },
	{ name: 'names', text: m.export_ph_names },
	{ name: 'caption', text: m.export_ph_caption },
	{ name: 'date_note', text: m.export_ph_date_note }
];

export const DEFAULT_TEMPLATE = PLACEHOLDER_TEXTS.map(({ name }) => `{${name}}`).join('\n');

// The text for a refused template (`{"detail": "unknown_placeholder", "placeholder": "x"}` from
// the preview, `"placeholders": [...]` from the save), or null for any other refusal.
export function unknownPlaceholderText(body: unknown): string | null {
	const { detail, placeholder, placeholders } = (body ?? {}) as {
		detail?: unknown;
		placeholder?: unknown;
		placeholders?: unknown;
	};
	if (detail !== 'unknown_placeholder') return null;
	const names = Array.isArray(placeholders)
		? placeholders.join(', ')
		: typeof placeholder === 'string'
			? placeholder
			: '';
	return m.export_unknown_placeholder({ names });
}
