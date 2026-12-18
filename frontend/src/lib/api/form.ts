// For `bodySerializer` of multipart endpoints: arrays become repeated fields, files stay files.
export function toFormData(body: object): FormData {
	const form = new FormData();
	for (const [key, value] of Object.entries(body)) {
		for (const item of Array.isArray(value) ? value : [value]) {
			if (item != null) form.append(key, item as string | Blob);
		}
	}
	return form;
}
