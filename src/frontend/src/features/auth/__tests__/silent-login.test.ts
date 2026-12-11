import { beforeEach, describe, expect, it } from "vitest";

import { attemptSilentLogin, canAttemptSilentLogin } from "../silent-login";

const RETRY_KEY = "silent_login_retry";

describe("silent login", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("allows an attempt when no retry time is stored", () => {
    expect(canAttemptSilentLogin()).toBe(true);
  });

  it("blocks attempts until the retry interval has elapsed", () => {
    localStorage.setItem(RETRY_KEY, String(Date.now() + 30_000));

    expect(canAttemptSilentLogin()).toBe(false);
    expect(attemptSilentLogin()).toBe(false);
  });

  it("allows an attempt once the retry time has passed", () => {
    localStorage.setItem(RETRY_KEY, String(Date.now() - 1));

    expect(canAttemptSilentLogin()).toBe(true);
  });

  it("ignores a corrupted retry time", () => {
    localStorage.setItem(RETRY_KEY, "not-a-number");

    expect(canAttemptSilentLogin()).toBe(true);
  });
});
