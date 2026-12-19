import { api } from '#lib/api/client.js';
import { codeText, errorText } from '#lib/errors.js';
import { m } from '#lib/paraglide/messages.js';

const ZIP_URL = '/api/v1/exports/zip';
// A refused ZIP request answers inside the frame within moments; the download itself does not need it.
const FRAME_LIFETIME_MS = 60_000;

// The file name of `attachment; filename="2024-05-01_001.jpg"`.
export function suggestedName(disposition: string | null, fallback: string): string {
	return /filename="([^"]+)"/.exec(disposition ?? '')?.[1] ?? fallback;
}

export function zipPayload(photoIds: string[], albumId?: string): string {
	return JSON.stringify({ photo_ids: photoIds, ...(albumId ? { album_id: albumId } : {}) });
}

// The text for what the frame shows when the server refused the ZIP: `{"detail": "export_busy"}`.
// A page around it (a browser's JSON viewer, a proxy's error page) may keep the JSON from parsing;
// the detail is then looked for in the text.
export function refusalText(body: string): string {
	let detail: unknown;
	try {
		detail = (JSON.parse(body) as { detail?: unknown }).detail;
	} catch {
		detail = /"detail"\s*:\s*"([a-z_]+)"/.exec(body)?.[1];
	}
	if (typeof detail === 'string') return codeText(detail);
	return Array.isArray(detail) ? m.error_validation() : m.error_unknown();
}

// What the request takes at most; more is refused before anything is sent.
export const ZIP_MAX = 1000;
export const EXPORT_MAX = 5000;

// The JPEG of one photo, saved by the browser; the error text, or null when it went through.
export async function downloadJpeg(photoId: string): Promise<string | null> {
	try {
		// fetched rather than linked, so that a refusal can be told instead of saved as a file
		const { data, error, response } = await api.GET('/photos/{photo_id}/export', {
			params: { path: { photo_id: photoId } },
			parseAs: 'blob'
		});
		if (!response.ok) return errorText(error, response);
		const link = document.createElement('a');
		link.href = URL.createObjectURL(data as Blob);
		link.download = suggestedName(response.headers.get('Content-Disposition'), `${photoId}.jpg`);
		link.click();
		setTimeout(() => URL.revokeObjectURL(link.href), 10_000);
		return null;
	} catch {
		return m.error_unknown();
	}
}

// Asks for a ZIP with a form that targets a hidden frame, so that the browser streams the file to
// disk (no copy in memory) and a refusal shows up in the frame instead of replacing the app. A
// download never loads a page into the frame; `refused` gets the text of one that did.
export function downloadZip(
	photoIds: string[],
	albumId: string | undefined,
	refused: (text: string) => void
) {
	const frame = document.createElement('iframe');
	frame.name = `zip-${crypto.randomUUID()}`;
	frame.hidden = true;
	frame.tabIndex = -1;
	frame.setAttribute('aria-hidden', 'true');
	const form = document.createElement('form');
	form.method = 'post';
	form.action = ZIP_URL;
	form.target = frame.name;
	form.hidden = true;
	const field = document.createElement('input');
	field.type = 'hidden';
	field.name = 'payload';
	field.value = zipPayload(photoIds, albumId);
	form.append(field);

	const done = () => {
		clearTimeout(timer);
		frame.remove();
	};
	const timer = setTimeout(done, FRAME_LIFETIME_MS);
	document.body.append(frame);
	frame.addEventListener('load', () => {
		const shown = frame.contentDocument;
		// the empty page of a new frame is no answer
		if (!shown || shown.location.href === 'about:blank') return;
		refused(shown.body?.textContent ?? '');
		done();
	});
	document.body.append(form);
	form.submit();
	form.remove();
}
