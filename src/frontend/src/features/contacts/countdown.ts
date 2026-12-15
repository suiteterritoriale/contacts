/** A timer that can pause. */
export type Countdown = { play: () => void; pause: () => void; stop: () => void };

/**
 * A timer that calls *onEnd* after *delay* milliseconds of play time.
 *
 * The countdown starts paused. `pause` keeps the remaining time, and `play`
 * continues from it. `stop` cancels the countdown.
 */
export const countdown = (delay: number, onEnd: () => void): Countdown => {
  let remaining = delay;
  let startedAt = 0;
  let handle: number | undefined;
  const stop = () => {
    window.clearTimeout(handle);
    handle = undefined;
  };
  return {
    play: () => {
      if (handle !== undefined) return;
      startedAt = performance.now();
      handle = window.setTimeout(onEnd, remaining);
    },
    pause: () => {
      if (handle === undefined) return;
      stop();
      remaining -= performance.now() - startedAt;
    },
    stop,
  };
};
