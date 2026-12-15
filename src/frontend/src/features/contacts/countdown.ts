/** A timer that can pause. */
export type Countdown = { play: () => void; pause: () => void; stop: () => void };

/**
 * A timer that calls `onEnd` after `delay` milliseconds of play time.
 *
 * The countdown starts paused. `pause` keeps the remaining time, and `play`
 * continues from it. `stop` cancels the countdown for good: after `stop`,
 * `play` does nothing.
 */
export const countdown = (delay: number, onEnd: () => void): Countdown => {
  let remaining = delay;
  let startedAt = 0;
  let handle: number | undefined;
  let stopped = false;
  const clear = () => {
    window.clearTimeout(handle);
    handle = undefined;
  };
  return {
    play: () => {
      if (stopped || handle !== undefined) return;
      startedAt = performance.now();
      handle = window.setTimeout(onEnd, remaining);
    },
    pause: () => {
      if (handle === undefined) return;
      clear();
      remaining -= performance.now() - startedAt;
    },
    stop: () => {
      stopped = true;
      clear();
    },
  };
};
