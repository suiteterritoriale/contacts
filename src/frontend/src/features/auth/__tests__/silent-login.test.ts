import { attemptSilentLogin, clearPendingSilentLogin } from "../silent-login";

vi.mock("@/features/api/utils", () => ({
  baseApiUrl: () => "http://api.test/api/v1.0/",
}));

const RETRY_KEY = "contacts_silent-login-retry";
const PENDING_KEY = "contacts_silent-login-pending";

describe("attemptSilentLogin", () => {
  const replace = vi.fn();

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-01-01T00:00:00Z"));
    localStorage.clear();
    sessionStorage.clear();
    replace.mockReset();
    vi.stubGlobal("location", { href: "http://app.test/contacts/", search: "", replace });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("redirects to the silent authenticate endpoint", () => {
    expect(attemptSilentLogin()).toBe(true);

    const url = new URL(replace.mock.calls[0][0] as string);
    expect(url.pathname).toBe("/api/v1.0/authenticate/");
    expect(url.searchParams.get("silent")).toBe("true");
    expect(url.searchParams.get("returnTo")).toBe("http://app.test/contacts/");
    expect(sessionStorage.getItem(PENDING_KEY)).toBe("1");
    expect(Number(localStorage.getItem(RETRY_KEY))).toBe(Date.now() + 30 * 1000);
  });

  it("does not retry during the cooldown", () => {
    attemptSilentLogin();
    clearPendingSilentLogin();
    vi.advanceTimersByTime(29 * 1000);

    expect(attemptSilentLogin()).toBe(false);
    expect(replace).toHaveBeenCalledTimes(1);
  });

  it("does not retry after a round trip slower than the cooldown", () => {
    attemptSilentLogin();
    vi.advanceTimersByTime(31 * 1000);

    expect(attemptSilentLogin()).toBe(false);
    expect(replace).toHaveBeenCalledTimes(1);
    expect(sessionStorage.getItem(PENDING_KEY)).toBeNull();

    vi.advanceTimersByTime(29 * 1000);
    expect(attemptSilentLogin()).toBe(false);

    vi.advanceTimersByTime(2 * 1000);
    expect(attemptSilentLogin()).toBe(true);
  });

  it("retries after the cooldown once the attempt is cleared", () => {
    attemptSilentLogin();
    clearPendingSilentLogin();
    vi.advanceTimersByTime(31 * 1000);

    expect(attemptSilentLogin()).toBe(true);
  });

  it("shares the cooldown between tabs", () => {
    attemptSilentLogin();
    // Another tab has its own sessionStorage, but the same localStorage.
    sessionStorage.clear();

    expect(attemptSilentLogin()).toBe(false);
    expect(replace).toHaveBeenCalledTimes(1);
  });

  it("ignores a corrupted retry time", () => {
    localStorage.setItem(RETRY_KEY, "not-a-number");

    expect(attemptSilentLogin()).toBe(true);
  });

  it("does not redirect when storage is unavailable", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("denied", "SecurityError");
    });

    expect(attemptSilentLogin()).toBe(false);
    expect(replace).not.toHaveBeenCalled();
  });

  it("does not redirect when the pending marker cannot be saved", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage) {
      if (this === sessionStorage) {
        throw new DOMException("full", "QuotaExceededError");
      }
    });

    expect(attemptSilentLogin()).toBe(false);
    expect(replace).not.toHaveBeenCalled();
  });

  it("does not redirect when the cooldown cannot be saved", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("full", "QuotaExceededError");
    });

    expect(attemptSilentLogin()).toBe(false);
    expect(replace).not.toHaveBeenCalled();
    expect(sessionStorage.getItem(PENDING_KEY)).toBeNull();
  });
});

describe("clearPendingSilentLogin", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("clears the pending marker and keeps the cooldown", () => {
    sessionStorage.setItem(PENDING_KEY, "1");
    localStorage.setItem(RETRY_KEY, "123");

    clearPendingSilentLogin();

    expect(sessionStorage.getItem(PENDING_KEY)).toBeNull();
    expect(localStorage.getItem(RETRY_KEY)).toBe("123");
  });

  it("ignores storage errors", () => {
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => {
      throw new DOMException("denied", "SecurityError");
    });

    expect(() => clearPendingSilentLogin()).not.toThrow();
  });
});
