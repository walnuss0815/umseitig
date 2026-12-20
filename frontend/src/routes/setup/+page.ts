import { loadAuthConfig } from '#lib/authConfig.js';
import type { PageLoad } from './$types';

export const load: PageLoad = async () => ({ auth: await loadAuthConfig() });
