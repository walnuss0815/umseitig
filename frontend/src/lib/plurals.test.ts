import { expect, test } from 'vitest';
import { albumDeleteText, tagDeleteText, tagRenameText, trashDeleteTitle } from './plurals.js';

test('the album delete text names the envelope only when there is one', () => {
	expect(albumDeleteText(5, true)).toBe(
		'The album and its envelope scan are deleted. The 5 photos in it stay in the library.'
	);
	expect(albumDeleteText(1, false)).toBe(
		'The album is deleted. The photo in it stays in the library.'
	);
	expect(albumDeleteText(0, false)).toBe('The album is deleted. It has no photos.');
});

test('counts of one and none have their own wording', () => {
	expect(trashDeleteTitle(1)).toBe('Delete 1 item for good?');
	expect(trashDeleteTitle(3)).toBe('Delete 3 items for good?');
	expect(tagDeleteText(0)).toBe('No photo has this tag.');
	expect(tagDeleteText(1)).not.toMatch(/\d/);
	expect(tagDeleteText(4)).toContain('4 photos');
	expect(tagRenameText(0)).toBe('No photo has this tag yet.');
	expect(tagRenameText(1)).not.toMatch(/\d/);
	expect(tagRenameText(2)).toContain('2 photos');
});
