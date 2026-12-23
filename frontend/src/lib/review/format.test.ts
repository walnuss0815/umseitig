import { expect, test } from 'vitest';
import { periodText } from '#lib/albums/form.js';
import type { PhotoOut, SuggestionOut } from '#lib/api/client.js';
import {
	agrees,
	candidateText,
	editedValue,
	editStart,
	keptName,
	originalText,
	rotationDelta,
	sortSuggestions,
	sourceText,
	valueText
} from './format.js';

const sug = (field: string, value: unknown, extra: Partial<SuggestionOut> = {}): SuggestionOut =>
	({
		id: field,
		field,
		value,
		origin: 'model',
		sources: [],
		album_id: null,
		side_id: null,
		created_at: '2026-01-01T00:00:00Z',
		...extra
	}) as SuggestionOut;

const date = {
	value: '1974-06-01T00:00:00',
	precision: 'season',
	approximate: false,
	text: 'Sommer 74',
	agreement: true
};

test('values read like the rest of the app says them', () => {
	expect(valueText(sug('date', date))).toBe('Summer 1974');
	expect(valueText(sug('place', { name: 'Wrocław', latitude: 51.1, longitude: 17.03 }))).toBe(
		'Wrocław · 51.1, 17.03'
	);
	expect(valueText(sug('place', { name: 'Neustadt', latitude: null, longitude: null }))).toBe(
		'Neustadt'
	);
	expect(valueText(sug('rotation', { rotation: 90 }))).toBe('Rotate to 90°');
	expect(valueText(sug('back_text', 'Für Oma <b>1974</b>'))).toBe('Für Oma <b>1974</b>');
	expect(
		valueText(sug('period', { text: 'Sommer 1974', start: '1974-06-01', end: '1974-08-31' }))
	).toBe(`Sommer 1974 (${periodText('1974-06-01', '1974-08-31')})`);
});

test('the text a model read is shown when it differs from the value', () => {
	expect(originalText(sug('date', date))).toBe('Sommer 74');
	expect(originalText(sug('date', { ...date, text: 'Summer 1974' }))).toBeNull();
	expect(originalText(sug('place', { name: 'Wrocław', text: 'Breslau' }))).toBe('Breslau');
	expect(originalText(sug('date', date, { origin: 'album_period' }))).toBeNull();
	expect(originalText(sug('caption', 'A lake'))).toBeNull();
	expect(agrees(sug('date', date))).toBe(true);
	expect(agrees(sug('caption', 'x'))).toBe(false);
});

test('the source names the reader and its model, the period or the check', () => {
	const reader = (slot: string | null, model: string) => ({
		reading_id: 'r',
		reader_slot: slot,
		model
	});
	expect(sourceText(sug('date', date, { sources: [reader('reader_1', 'gemma')] }))).toBe(
		'reader 1 (gemma)'
	);
	expect(
		sourceText(sug('date', date, { sources: [reader('reader_1', 'a'), reader('reader_2', 'b')] }))
	).toBe('reader 1 (a), reader 2 (b)');
	expect(sourceText(sug('rotation', {}, { sources: [reader(null, 'orientation')] }))).toBe(
		'orientation check'
	);
	expect(sourceText(sug('date', date, { origin: 'album_period' }))).toBe('album period');
	expect(sourceText(sug('place', {}, { origin: 'lookup', sources: [] }))).toBe('place database');
	expect(sourceText(sug('place', { source: 'custom' }, { origin: 'lookup' }))).toBe('your places');
	expect(
		sourceText(sug('place', {}, { ai_match: true, sources: [reader(null, 'place_synonym')] }))
	).toBe('AI');
	expect(sourceText(sug('period', {}, { album_id: 'a', sources: [reader('reader_2', 'b')] }))).toBe(
		'envelope, reader 2 (b)'
	);
});

test('suggestions are sorted by their fixed number', () => {
	const list = [
		sug('caption', 'c'),
		sug('rotation', { rotation: 90 }, { id: 'rb', side_id: 'B' }),
		sug('date', date),
		sug('place', {}),
		sug('rotation', { rotation: 90 }, { id: 'rf', side_id: 'F' })
	];
	expect(sortSuggestions(list, { front: 'F', back: 'B' }).map((x) => x.id)).toEqual([
		'date',
		'place',
		'caption',
		'rf',
		'rb'
	]);
});

test('a rotation is shown turned by the difference to the side now', () => {
	expect(rotationDelta(0, 90)).toBe(90);
	expect(rotationDelta(90, 0)).toBe(270);
	expect(rotationDelta(270, 90)).toBe(180);
	expect(rotationDelta(180, 180)).toBe(0);
});

test('candidates tell the place, the name that was read and the size', () => {
	const c = {
		name: 'Wrocław',
		admin1: 'Lower Silesia',
		country: 'PL',
		matched_name: 'Breslau',
		population: 640000
	} as Parameters<typeof candidateText>[0];
	expect(candidateText(c, 'en')).toBe('Wrocław, Lower Silesia, PL (Breslau) · 640,000 inhabitants');
});

test('a custom place is told by its name and the name that matched', () => {
	const c = {
		name: "Grandma's house",
		admin1: null,
		country: null,
		matched_name: "Oma's",
		source: 'custom',
		match: 'exact'
	} as Parameters<typeof candidateText>[0];
	expect(candidateText(c, 'en')).toBe("Grandma's house (Oma's)");
});

test('a prefix match is listed under the name that matched', () => {
	const c = {
		name: 'Wrocław',
		admin1: 'Lower Silesia',
		country: 'PL',
		matched_name: 'Breslau',
		population: 640000,
		source: 'geonames',
		match: 'prefix'
	} as Parameters<typeof candidateText>[0];
	expect(candidateText(c, 'en')).toBe('Breslau — Wrocław, Lower Silesia, PL · 640,000 inhabitants');
});

test('an edit starts from what a person reads and ends as the API takes it', () => {
	expect(editStart(sug('date', date))).toBe('Sommer 74');
	expect(editStart(sug('rotation', { rotation: 180 }))).toBe('180');
	expect(editStart(sug('names', 'Anna, Karl'))).toBe('Anna, Karl');
	const none = { name: '', latitude: '', longitude: '' };
	expect(editedValue(sug('names', ''), '  Anna  ', none)).toBe('Anna');
	expect(editedValue(sug('names', ''), '  ', none)).toBeNull();
	expect(editedValue(sug('rotation', {}), '270', none)).toBe(270);
	const place = { name: ' Brno ', latitude: '49,19', longitude: '16.6' };
	expect(editedValue(sug('place', {}), '', place)).toEqual({
		name: 'Brno',
		latitude: 49.19,
		longitude: 16.6
	});
	expect(editedValue(sug('place', {}), '', { ...place, longitude: '' })).toBeNull();
	expect(editedValue(sug('place', {}), '', { name: '', latitude: '', longitude: '' })).toBeNull();
	expect(editedValue(sug('place', {}), '', { ...place, latitude: 'x' })).toBeNull();
});

test('the current value of a field is empty until it has one', async () => {
	const { currentText } = await import('./format.js');
	const photo = {
		date_value: null,
		date_text: null,
		back_text: 'Oma',
		place_name: null,
		latitude: null,
		longitude: null,
		front: { id: 'f', rotation: 90 },
		back: { id: 'b', rotation: 0 }
	} as unknown as PhotoOut;
	expect(currentText(sug('date', {}), photo, null)).toBeNull();
	expect(currentText(sug('back_text', ''), photo, null)).toBe('Oma');
	expect(currentText(sug('rotation', {}, { side_id: 'f' }), photo, null)).toBe('90°');
	expect(currentText(sug('rotation', {}, { side_id: 'b' }), photo, null)).toBeNull();
});

test('a place that only adds coordinates to the saved name keeps the name', () => {
	const photo = { place_name: "Oma's", latitude: null, longitude: null } as PhotoOut;
	const value = { name: "Oma's", latitude: 51.1, longitude: 17 };
	expect(keptName(sug('place', value, { origin: 'lookup' }), photo, null)).toBe("Oma's");
	// the model taking the saved name to mean a custom place
	expect(keptName(sug('place', value, { origin: 'model' }), photo, null)).toBe("Oma's");
	// apostrophe variants and outer spaces are the same name
	expect(
		keptName(sug('place', { ...value, name: ' Oma\u2019s ' }, { origin: 'lookup' }), photo, null)
	).toBe("Oma's");
	// case and spelling variants are the same name, as the backend folds them
	expect(
		keptName(sug('place', { ...value, name: "OMA's" }, { origin: 'lookup' }), photo, null)
	).toBe("Oma's");
	const strasse = { place_name: 'Große Straße', latitude: null } as PhotoOut;
	expect(
		keptName(
			sug('place', { ...value, name: 'Grosse Strasse' }, { origin: 'lookup' }),
			strasse,
			null
		)
	).toBe('Große Straße');
	// candidates alone add nothing before a choice
	expect(
		keptName(sug('place', { name: "Oma's" }, { origin: 'lookup', candidates: [{}] }), photo, null)
	).toBeNull();
	// another name, coordinates already there, or no coordinates to add: a real change
	expect(keptName(sug('place', { ...value, name: 'Rom' }), photo, null)).toBeNull();
	expect(keptName(sug('place', value), { ...photo, latitude: 1 }, null)).toBeNull();
	expect(keptName(sug('place', { name: "Oma's", latitude: null }), photo, null)).toBeNull();
	expect(keptName(sug('place', value, { origin: 'album_period' }), photo, null)).toBeNull();
	expect(keptName(sug('caption', "Oma's"), photo, null)).toBeNull();
});
