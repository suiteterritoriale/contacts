import { baseApiUrl } from "@/features/api/utils";

/** Minimum delay between two silent login attempts. */
const SILENT_LOGIN_RETRY_INTERVAL = 30 * 1000;

const SILENT_LOGIN_RETRY_KEY = "silent_login_retry";

/**
 * Replace the current window location with the silent login URL.
 *
 * The silent login URL is the same as the login URL, but with the silent
 * parameter set to true and the returnTo parameter set to the current window
 * location so the OIDC callback redirects the user back to where they were.
 */
const silentLogin = () => {
  const url = new URL("authenticate/", baseApiUrl());
  url.searchParams.set("silent", "true");
  url.searchParams.set("returnTo", window.location.href);
  window.location.replace(url.href);
};

/** Check if a silent login can be triggered according to the last retry time. */
export const canAttemptSilentLogin = () => {
  try {
    const lastRetryDate = Number(localStorage.getItem(SILENT_LOGIN_RETRY_KEY));
    if (!lastRetryDate || Number.isNaN(lastRetryDate)) return true;
    return Date.now() > lastRetryDate;
  } catch {
    // Storage unavailable (private browsing, quota): allow the attempt.
    return true;
  }
};

/** Set the next retry time in localStorage. */
const setNextRetryTime = () => {
  try {
    localStorage.setItem(SILENT_LOGIN_RETRY_KEY, String(Date.now() + SILENT_LOGIN_RETRY_INTERVAL));
  } catch {
    // Storage unavailable: the navigation started below still guards this run.
  }
};

/**
 * Attempt to perform a silent login.
 *
 * Returns false when the retry interval has not elapsed yet, so callers can
 * fall back to the regular login flow.
 */
export const attemptSilentLogin = () => {
  if (!canAttemptSilentLogin()) return false;
  setNextRetryTime();
  silentLogin();
  return true;
};
