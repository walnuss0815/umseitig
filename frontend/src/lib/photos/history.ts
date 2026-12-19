import { m } from '#lib/paraglide/messages.js';
import { formatDate } from '#lib/photos/dates.js';

const labels: Record<string, () => string> = {
	date: () => m.photopage_field_date(),
	own_description: () => m.photopage_field_own_description(),
	back_text: () => m.photopage_field_back_text(),
	back_names: () => m.photopage_field_back_names(),
	caption: () => m.photopage_field_caption(),
	place: () => m.photopage_field_place(),
	tags: () => m.photopage_field_tags(),
	albums: () => m.photopage_field_albums(),
	'front.rotation': () => m.photopage_change_front_rotation(),
	'front.crop': () => m.photopage_change_front_crop(),
	'back.rotation': () => m.photopage_change_back_rotation(),
	'back.crop': () => m.photopage_change_back_crop()
};

export const fieldLabel = (field: string) => labels[field]?.() ?? field;

type Value = Record<string, unknown> | unknown[] | string | number | null | undefined;

// A history value as one line of text. `albums` maps album ids to names; ids of albums that are
// gone stay as they are.
export function describeValue(field: string, value: unknown, albums: Map<string, string>): string {
	const none = m.photopage_none();
	const v = value as Value;
	if (v === null || v === undefined || v === '') return none;
	if (field === 'date') {
		const d = v as { value?: string | null; precision?: string | null; text?: string | null };
		if (!d.value) return d.text || none;
		const shown = formatDate(d.value, d.precision ?? null);
		return d.text ? `${d.text} → ${shown}` : shown;
	}
	if (field === 'place') {
		const p = v as { name?: string | null; latitude?: number | null; longitude?: number | null };
		const coordinates = p.latitude == null ? '' : `${p.latitude}, ${p.longitude}`;
		return [p.name, coordinates].filter(Boolean).join(' · ') || none;
	}
	if (field === 'tags') return (v as string[]).join(', ') || none;
	if (field === 'albums')
		return (v as string[]).map((id) => albums.get(id) ?? id).join(', ') || none;
	if (field.endsWith('.rotation')) return `${v as number}°`;
	if (field.endsWith('.crop')) return m.photopage_crop_set();
	return String(value);
}
