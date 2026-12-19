import { expect, test } from 'vitest';
import { m } from '#lib/paraglide/messages.js';
import { refusalText, suggestedName, zipPayload } from './download.js';

test('the file name comes from the content disposition', () => {
	expect(suggestedName('attachment; filename="1974-06-01_001.jpg"', 'x.jpg')).toBe(
		'1974-06-01_001.jpg'
	);
	expect(suggestedName(null, 'x.jpg')).toBe('x.jpg');
	expect(suggestedName('attachment', 'x.jpg')).toBe('x.jpg');
});

test('the ZIP request names the photos and, when given, the album', () => {
	expect(JSON.parse(zipPayload(['a', 'b']))).toEqual({ photo_ids: ['a', 'b'] });
	expect(JSON.parse(zipPayload(['a'], 'album'))).toEqual({ photo_ids: ['a'], album_id: 'album' });
});

test('a refused ZIP is told in words, whatever the frame showed', () => {
	expect(refusalText('{"detail":"export_busy"}')).toBe(m.error_export_busy());
	expect(refusalText('{"detail":[{"loc":["body"]}]}')).toBe(m.error_validation());
	expect(refusalText('{"detail":"nobody_knows_this"}')).toBe('nobody_knows_this');
	// the JSON inside a page of its own is found all the same
	expect(refusalText('<html><pre>{"detail": "export_busy"</pre></html>')).toBe(
		m.error_export_busy()
	);
	expect(refusalText('<html>502 Bad Gateway</html>')).toBe(m.error_unknown());
	expect(refusalText('')).toBe(m.error_unknown());
});
