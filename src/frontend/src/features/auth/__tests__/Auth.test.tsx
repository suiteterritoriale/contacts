import { act } from "react";
import { createRoot, Root } from "react-dom/client";

import { APIError } from "@/features/api/APIError";
import { fetchAPI } from "@/features/api/fetchApi";
import { ApiConfig } from "@/features/api/types";
import { ConfigContext } from "@/features/config/ConfigProvider";
import { Auth, useAuth } from "../Auth";

vi.mock("@/features/api/utils", () => ({
  baseApiUrl: () => "http://api.test/api/v1.0/",
}));
vi.mock("@/features/api/fetchApi", () => ({ fetchAPI: vi.fn() }));
vi.mock("@/features/i18n/initI18n", () => ({
  default: { language: "en", changeLanguage: vi.fn() },
}));
vi.mock("@/features/ui/components/spinner/SpinnerPage", () => ({
  SpinnerPage: () => <div>spinner</div>,
}));

const PENDING_KEY = "contacts_silent-login-pending";

const Probe = () => {
  const { user } = useAuth();
  return <div>{user ? `user:${user.email}` : "anonymous"}</div>;
};

describe("Auth", () => {
  const replace = vi.fn();
  let container: HTMLDivElement;
  let root: Root;

  const render = async (silentLogin: boolean, redirect: boolean) => {
    const config = { FRONTEND_SILENT_LOGIN_ENABLED: silentLogin } as ApiConfig;
    await act(async () => {
      root.render(
        <ConfigContext.Provider value={{ config }}>
          <Auth redirect={redirect}>
            <Probe />
          </Auth>
        </ConfigContext.Provider>,
      );
    });
  };

  const redirectedTo = () => new URL(replace.mock.calls[0][0] as string);

  beforeAll(() => {
    (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  });

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    replace.mockReset();
    vi.stubGlobal("location", { href: "http://app.test/contacts/", search: "", replace });
    vi.mocked(fetchAPI).mockRejectedValue(new APIError(401, {}));
    container = document.createElement("div");
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => root.unmount());
    vi.unstubAllGlobals();
  });

  it("starts a silent login and keeps the spinner", async () => {
    await render(true, false);

    expect(redirectedTo().searchParams.get("silent")).toBe("true");
    expect(container.textContent).toBe("spinner");
  });

  it("starts a silent login before the interactive login", async () => {
    await render(true, true);

    expect(replace).toHaveBeenCalledTimes(1);
    expect(redirectedTo().searchParams.get("silent")).toBe("true");
  });

  it("shows the anonymous page when the silent login fails", async () => {
    sessionStorage.setItem(PENDING_KEY, "1");

    await render(true, false);

    expect(replace).not.toHaveBeenCalled();
    expect(container.textContent).toBe("anonymous");
  });

  it("falls back to the interactive login when the silent login fails", async () => {
    sessionStorage.setItem(PENDING_KEY, "1");

    await render(true, true);

    expect(replace).toHaveBeenCalledTimes(1);
    expect(redirectedTo().searchParams.has("silent")).toBe(false);
    expect(redirectedTo().searchParams.get("returnTo")).toBe("http://app.test/contacts/");
    expect(container.textContent).toBe("spinner");
  });

  it("clears the pending marker after login", async () => {
    sessionStorage.setItem(PENDING_KEY, "1");
    vi.mocked(fetchAPI).mockResolvedValue(
      new Response(JSON.stringify({ email: "a@example.com", can_access: true })),
    );

    await render(true, false);

    expect(sessionStorage.getItem(PENDING_KEY)).toBeNull();
    expect(container.textContent).toBe("user:a@example.com");
  });

  it("does not start a silent login when the flag is off", async () => {
    await render(false, false);

    expect(replace).not.toHaveBeenCalled();
    expect(container.textContent).toBe("anonymous");
  });

  it("starts the interactive login when the flag is off", async () => {
    await render(false, true);

    expect(replace).toHaveBeenCalledTimes(1);
    expect(redirectedTo().searchParams.has("silent")).toBe(false);
    expect(container.textContent).toBe("spinner");
  });
});
