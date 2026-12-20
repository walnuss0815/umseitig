// A swipe only moves along the review queue: it never saves, accepts or ignores anything.
export const MIN_DISTANCE = 60;

// Left is "next", right is "previous"; a mostly vertical or a short move is no swipe.
export function swipeDirection(dx: number, dy: number): 'next' | 'previous' | null {
	if (Math.abs(dx) < MIN_DISTANCE || Math.abs(dx) < 2 * Math.abs(dy)) return null;
	return dx < 0 ? 'next' : 'previous';
}

export function swipe(node: HTMLElement, onswipe: (direction: 'next' | 'previous') => void) {
	let start: { id: number; x: number; y: number } | null = null;
	let swiped = false;

	const down = (event: PointerEvent) => {
		// a finger only: a mouse drag selects text and moves the zoomed image
		start =
			event.pointerType === 'touch'
				? { id: event.pointerId, x: event.clientX, y: event.clientY }
				: null;
		swiped = false;
	};
	const up = (event: PointerEvent) => {
		if (!start || event.pointerId !== start.id) return;
		const direction = swipeDirection(event.clientX - start.x, event.clientY - start.y);
		start = null;
		if (!direction) return;
		swiped = true;
		onswipe(direction);
	};
	const cancel = () => (start = null);
	// the tap that ends a swipe must not open the zoom of the image under the finger
	const click = (event: MouseEvent) => {
		if (!swiped) return;
		swiped = false;
		event.stopPropagation();
		event.preventDefault();
	};

	node.addEventListener('pointerdown', down);
	node.addEventListener('pointerup', up);
	node.addEventListener('pointercancel', cancel);
	node.addEventListener('click', click, true);
	return {
		update(next: typeof onswipe) {
			onswipe = next;
		},
		destroy() {
			node.removeEventListener('pointerdown', down);
			node.removeEventListener('pointerup', up);
			node.removeEventListener('pointercancel', cancel);
			node.removeEventListener('click', click, true);
		}
	};
}
