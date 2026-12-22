import { m } from '#lib/paraglide/messages.js';

// A tag value as text; what a person typed or a model read is never markup.
export const tagText = (value: string): string => (value === '' ? m.photopage_none() : value);
