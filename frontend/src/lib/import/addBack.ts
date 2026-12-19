import { toast } from 'svelte-sonner';
import { api } from '#lib/api/client.js';
import { toFormData } from '#lib/api/form.js';
import { errorText } from '#lib/errors.js';
import { m } from '#lib/paraglide/messages.js';

// Sends `file` as the back of a photo and tells the user how it went. Never throws.
export async function addBack(photoId: string, version: number, file: File): Promise<void> {
	try {
		const { error, response } = await api.POST('/photos/{photo_id}/back', {
			params: { path: { photo_id: photoId } },
			body: { file: file as unknown as string, version },
			bodySerializer: toFormData
		});
		if (error) {
			toast.error(response.status === 422 ? m.error_back_unreadable() : errorText(error, response));
		} else {
			toast.success(m.back_added());
		}
	} catch {
		toast.error(m.error_unknown());
	}
}
