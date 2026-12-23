import { expect, test } from 'vitest';
import { placeKey } from './key.js';

// the cases of the backend's test_normalise and test_place_search
test.each([
	['München', 'munchen'],
	['MÜNCHEN', 'munchen'],
	['Weißenfels', 'weissenfels'],
	['Groß-Gerau', 'gross gerau'],
	['  Gross   Gerau ', 'gross gerau'],
	['Wrocław', 'wroclaw'],
	['Saint–Étienne', 'saint etienne'],
	['Muenchen', 'muenchen'],
	['Søren Æble', 'soren aeble'],
	['OMA’S', "oma's"],
	['Oma´s', "oma's"],
	['Oma`s', "oma's"],
	['Oma\u02bcs', "oma's"]
])('placeKey(%j) is %j', (raw, expected) => {
	expect(placeKey(raw)).toBe(expected);
});

test('apostrophe variants and case are one name', () => {
	expect(placeKey('Oma´s')).toBe(placeKey("oma's"));
	expect(placeKey('Grossmutters Garten')).toBe(placeKey('Großmutters Garten'));
});
