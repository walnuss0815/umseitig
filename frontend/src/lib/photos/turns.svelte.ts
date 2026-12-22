import { normalize, type Rotation } from './rotate.js';

// Quarter turns that are shown at once and saved together: turns within `delay` ms make one send.
export class Turns {
	// turns not yet confirmed by the server, in degrees
	#extra = $state(0);
	#open = $state(false);
	#timer: ReturnType<typeof setTimeout> | null = null;
	#draining = false;
	#keepalive = false;
	#done: Promise<void> = Promise.resolve();
	#saved: () => number;
	#send: (rotation: Rotation, options: { keepalive: boolean }) => Promise<boolean>;
	#delay: number;

	constructor(
		saved: () => number,
		send: (rotation: Rotation, options: { keepalive: boolean }) => Promise<boolean>,
		delay = 1000
	) {
		this.#saved = saved;
		this.#send = send;
		this.#delay = delay;
	}

	// The saved rotation plus the turns that are not yet confirmed.
	get rotation(): Rotation {
		return normalize(this.#saved() + this.#extra);
	}

	// Whether a turn waits for its send or is being sent.
	get pending(): boolean {
		return this.#open;
	}

	turn(by: 90 | -90): void {
		this.#extra += by;
		this.#open = true;
		this.#clear();
		this.#timer = setTimeout(() => {
			this.#timer = null;
			void this.flush();
		}, this.#delay);
	}

	// Sends what is open now, or waits for the send that runs. `keepalive` is for a page that is
	// going away: the browser finishes such a request after the page is gone.
	flush(keepalive = false): Promise<void> {
		this.#keepalive ||= keepalive;
		this.#clear();
		if (!this.#draining) {
			this.#draining = true;
			this.#done = this.#drain();
		}
		return this.#done;
	}

	#clear() {
		if (this.#timer) clearTimeout(this.#timer);
		this.#timer = null;
	}

	// A turn made during a send waits for its own timer and is sent on top of the saved result.
	async #drain() {
		try {
			while (this.#extra !== 0 && this.#timer === null) {
				const by = this.#extra;
				let ok = false;
				try {
					ok = await this.#send(normalize(this.#saved() + by), {
						keepalive: this.#keepalive
					});
				} catch {
					// a failed send drops the turns like a refused one
				}
				this.#extra = ok ? this.#extra - by : 0;
			}
		} finally {
			this.#draining = false;
			this.#keepalive = false;
			this.#open = this.#timer !== null;
		}
	}
}
