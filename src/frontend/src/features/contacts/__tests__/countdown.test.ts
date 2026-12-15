import { countdown } from "../countdown";

describe("countdown", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "performance"] });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("calls onEnd after the delay", () => {
    const onEnd = vi.fn();
    countdown(1000, onEnd).play();

    vi.advanceTimersByTime(999);
    expect(onEnd).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(onEnd).toHaveBeenCalledTimes(1);
  });

  it("does not start before play", () => {
    const onEnd = vi.fn();
    countdown(1000, onEnd);

    vi.advanceTimersByTime(5000);
    expect(onEnd).not.toHaveBeenCalled();
  });

  it("keeps the remaining time during a pause", () => {
    const onEnd = vi.fn();
    const timer = countdown(1000, onEnd);
    timer.play();
    vi.advanceTimersByTime(600);
    timer.pause();

    vi.advanceTimersByTime(5000);
    expect(onEnd).not.toHaveBeenCalled();

    timer.play();
    vi.advanceTimersByTime(399);
    expect(onEnd).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(onEnd).toHaveBeenCalledTimes(1);
  });

  it("ignores a second play and a second pause", () => {
    const onEnd = vi.fn();
    const timer = countdown(1000, onEnd);
    timer.play();
    vi.advanceTimersByTime(500);
    timer.play();
    timer.pause();
    timer.pause();
    timer.play();

    vi.advanceTimersByTime(500);
    expect(onEnd).toHaveBeenCalledTimes(1);
  });

  it("never calls onEnd again after the end", () => {
    const onEnd = vi.fn();
    const timer = countdown(1000, onEnd);
    timer.play();
    vi.advanceTimersByTime(1000);
    timer.pause();
    timer.play();

    vi.advanceTimersByTime(5000);
    expect(onEnd).toHaveBeenCalledTimes(1);
  });

  it("never calls onEnd after stop, also after a new play", () => {
    const onEnd = vi.fn();
    const timer = countdown(1000, onEnd);
    timer.play();
    timer.stop();
    timer.play();

    vi.advanceTimersByTime(5000);
    expect(onEnd).not.toHaveBeenCalled();
  });
});
