import { m } from '#lib/paraglide/messages.js';

export const roleOptions = () => [
	{ value: 'admin', label: m.role_admin() },
	{ value: 'editor', label: m.role_editor() },
	{ value: 'viewer', label: m.role_viewer() }
];
