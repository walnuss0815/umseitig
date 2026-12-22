import { toast } from 'svelte-sonner';
import { api } from '#lib/api/client.js';
import { toFormData } from '#lib/api/form.js';
import { errorText } from '#lib/errors.js';
import { failureText } from '#lib/import/labels.js';
import { m } from '#lib/paraglide/messages.js';

// A 422 carries a failure code as its detail (a list when the request itself was malformed), and
// so does the 500 for a failure to store the file.
function refusedText(error: unknown): string {
	const detail = (error as { detail?: unknown } | undefined)?.detail;
	return failureText(
		typeof detail === 'string' ? detail : null,
		m.error_back_unreadable(),
		m.error_back_unreadable
	);
}

// Sends `file` as the back of a photo and tells the user how it went. Never throws.
export async function addBack(photoId: string, version: number, file: File): Promise<void> {
	try {
		const { error, response } = await api.POST('/photos/{photo_id}/back', {
			params: { path: { photo_id: photoId } },
			body: { file: file as unknown as string, version },
			bodySerializer: toFormData
		});
		// a proxy refusing the body answers with an empty or HTML body: `error` is "" then
		if (!response.ok) {
			const failed =
				response.status === 422 ||
				(response.status === 500 &&
					(error as { detail?: unknown } | undefined)?.detail === 'internal_error');
			toast.error(failed ? refusedText(error) : errorText(error, response));
		} else {
			toast.success(m.back_added());
		}
	} catch {
		toast.error(m.error_unknown());
	}
}
