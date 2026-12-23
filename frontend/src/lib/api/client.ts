import createClient from 'openapi-fetch';
import type { components, paths } from './schema';

export const api = createClient<paths>({
	baseUrl: '/api/v1',
	credentials: 'same-origin',
	headers: { 'X-Umseitig': '1' }
});

// A login lost in another tab or by an admin: go to the login page and come back afterwards.
// The login itself and the session check in the root layout answer 401 on purpose.
const expected401 = ({ method, url }: Request) => {
	const path = new URL(url).pathname;
	return (
		(method === 'POST' && path.endsWith('/auth/login')) ||
		(method === 'GET' && path.endsWith('/users/me'))
	);
};

api.use({
	onResponse({ request, response }) {
		if (response.status === 401 && !expected401(request)) {
			location.assign(`/login?next=${encodeURIComponent(location.pathname + location.search)}`);
		}
	}
});

export type UserOut = components['schemas']['UserOut'];
export type SessionOut = components['schemas']['SessionOut'];
export type SideOut = components['schemas']['SideOut'];
export type PairOut = components['schemas']['PairOut'];
export type LoadOut = components['schemas']['LoadOut'];
export type CheckOut = components['schemas']['CheckOut'];
export type BulkItem = components['schemas']['BulkPhoto'] | components['schemas']['BulkSide'];
export type PhotoItem = components['schemas']['PhotoItem'];
export type PhotoPage = components['schemas']['PhotoPage'];
export type Neighbours = components['schemas']['Neighbours'];
export type PhotoRef = components['schemas']['BulkItem'];
export type BulkSet = components['schemas']['BulkSet'];
export type AlbumOut = components['schemas']['AlbumOut'];
export type AlbumDetail = components['schemas']['AlbumDetail'];
export type AlbumPatch = components['schemas']['AlbumPatch'];
export type TrashOut = components['schemas']['TrashOut'];
export type TrashPhoto = components['schemas']['TrashPhoto'];
export type TrashSide = components['schemas']['TrashSide'];
export type TagOut = components['schemas']['TagOut'];
export type ParsedDate = components['schemas']['ParsedDate'];
export type PhotoOut = components['schemas']['PhotoOut'];
export type PhotoPatch = components['schemas']['PhotoPatch'];
export type PhotoSideOut = components['schemas']['PhotoSideOut'];
export type HistoryOut = components['schemas']['HistoryOut'];
export type ExportPreviewOut = components['schemas']['ExportPreviewOut'];
export type SideEditOut = components['schemas']['SideEditOut'];
export type TargetOut = components['schemas']['TargetOut'];
export type RunOut = components['schemas']['RunOut'];
export type RunDetail = components['schemas']['RunDetail'];
export type PreflightOut = components['schemas']['PreflightOut'];
export type CheckResult = components['schemas']['CheckResult'];
export type DuplicateOut = components['schemas']['DuplicateOut'];
export type DuplicatePage = components['schemas']['DuplicatePage'];
export type MergeIn = components['schemas']['MergeIn'];
export type QualityOut = components['schemas']['QualityOut'];
export type KeptChange = components['schemas']['KeptChange'];
export type AuthConfig = components['schemas']['AuthConfig'];
export type AuthSettings = components['schemas']['AuthSettings'];
export type AuthWarning = components['schemas']['AuthWarning'];
export type SuggestionOut = components['schemas']['SuggestionOut'];
export type Candidate = components['schemas']['Candidate'];
export type CustomPlaceOut = components['schemas']['CustomPlaceOut'];
export type CustomPlaceSaved = components['schemas']['CustomPlaceSaved'];
export type OldPlace = components['schemas']['OldPlace'];
export type MapSettings = components['schemas']['MapSettings'];
export type AlbumRef = components['schemas']['AlbumRef'];
export type ReaderOut = components['schemas']['ReaderOut'];
export type ReaderIn = components['schemas']['ReaderIn'];
export type AiSettings = components['schemas']['SettingsOut'];
