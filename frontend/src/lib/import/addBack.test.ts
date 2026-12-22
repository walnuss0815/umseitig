import { beforeEach, expect, test, vi } from 'vitest';
import { m } from '#lib/paraglide/messages.js';

const post = vi.hoisted(() => vi.fn());
const toast = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn() }));
vi.mock('#lib/api/client.js', () => ({ api: { POST: post } }));
vi.mock('svelte-sonner', () => ({ toast }));

import { addBack } from './addBack.js';

const file = new File(['x'], 'back.jpg');
const refused = (detail: unknown) => ({
	error: { detail },
	response: new Response(null, { status: 422 })
});

beforeEach(() => vi.clearAllMocks());

test('a refused back says why, in the app language', async () => {
	post.mockResolvedValueOnce(refused('heic_unsupported'));
	await addBack('p', 1, file);
	expect(toast.error).toHaveBeenCalledWith(m.failure_heic_unsupported());
});

test('a failure to store the back says so, not "unknown"', async () => {
	post.mockResolvedValueOnce({
		error: { detail: 'internal_error' },
		response: new Response(null, { status: 500 })
	});
	post.mockResolvedValueOnce({ error: {}, response: new Response(null, { status: 500 }) });
	await addBack('p', 1, file);
	await addBack('p', 1, file);
	expect(toast.error).toHaveBeenNthCalledWith(1, m.failure_internal_error());
	expect(toast.error).toHaveBeenNthCalledWith(2, m.error_unknown());
});

test('a proxy refusing the body with an empty answer shows the error', async () => {
	post.mockResolvedValueOnce({ error: '', response: new Response(null, { status: 413 }) });
	await addBack('p', 1, file);
	expect(toast.success).not.toHaveBeenCalled();
	expect(toast.error).toHaveBeenCalledWith(m.error_body_too_large());
});

test('a back with several pages says so', async () => {
	post.mockResolvedValueOnce(refused('one_page_only'));
	await addBack('p', 1, file);
	expect(toast.error).toHaveBeenCalledWith(m.failure_one_page_only());
});

test('a 422 without a known code keeps the old text', async () => {
	post.mockResolvedValueOnce(refused([{ loc: ['body', 'file'], msg: 'x', type: 'x' }]));
	post.mockResolvedValueOnce(refused('from_the_future'));
	await addBack('p', 1, file);
	await addBack('p', 1, file);
	expect(toast.error).toHaveBeenNthCalledWith(1, m.error_back_unreadable());
	expect(toast.error).toHaveBeenNthCalledWith(2, m.error_back_unreadable());
});
