// Mirrors the backend's `place_key` (places/normalise.py): the names two places are the same by.
// Keep the two in step.
const APOSTROPHES = /[\u2019\u02bc\u2018`\u00b4]/g;
// letters NFKD does not split into base letter and accent
const EXTRA: Record<string, string> = {
	ł: 'l',
	ø: 'o',
	đ: 'd',
	ð: 'd',
	æ: 'ae',
	œ: 'oe'
};
// whitespace and dash punctuation (hyphen, non-breaking hyphen, en/em dash, minus)
const SEPARATORS = /[\s\-\u2010-\u2015\u2212]+/g;

export function placeKey(text: string): string {
	return text
		.replace(APOSTROPHES, "'")
		.normalize('NFKD')
		.replace(/\p{M}/gu, '')
		.toLowerCase()
		.replace(/ß/g, 'ss')
		.replace(/[łøđðæœ]/g, (c) => EXTRA[c])
		.replace(SEPARATORS, ' ')
		.trim();
}
