import { m } from '#lib/paraglide/messages.js';

// Wording that depends on a count: none, one, many.
export const albumDeleteText = (photos: number, envelope: boolean) =>
	`${envelope ? m.album_delete_lead_envelope() : m.album_delete_lead()} ${
		photos === 0
			? m.album_delete_photos_none()
			: photos === 1
				? m.album_delete_photos_one()
				: m.album_delete_photos({ count: photos })
	}`;

export const trashDeleteTitle = (count: number) =>
	count === 1 ? m.trash_delete_title_one() : m.trash_delete_title({ count });

export const tagRenameText = (count: number) =>
	count === 0
		? m.tags_rename_text_none()
		: count === 1
			? m.tags_rename_text_one()
			: m.tags_rename_text({ count });

export const tagDeleteText = (count: number) =>
	count === 0
		? m.tags_delete_text_none()
		: count === 1
			? m.tags_delete_text_one()
			: m.tags_delete_text({ count });
