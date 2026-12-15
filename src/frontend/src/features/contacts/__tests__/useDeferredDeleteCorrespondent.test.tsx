import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { correspondentsDestroy } from "@/features/api/gen/correspondents/correspondents";
import type { Correspondent } from "@/features/api/gen/models";
import { Toaster } from "@/features/ui/components/toaster/Toaster";
import { useDeferredDeleteCorrespondent } from "../hooks/useDeferredDeleteCorrespondent";

const { invalidate } = vi.hoisted(() => ({ invalidate: vi.fn() }));

vi.mock("@/features/api/gen/correspondents/correspondents", () => ({
  correspondentsDestroy: vi.fn(),
}));
vi.mock("../hooks/useContactsQueries", () => ({ useInvalidate: () => invalidate }));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: { name?: string }) =>
      options?.name ? `${key}:${options.name}` : key,
  }),
}));
vi.mock("@gouvfr-lasuite/ui-components", () => ({
  Button: ({
    children,
    onClick,
    disabled,
  }: {
    children: React.ReactNode;
    onClick: () => void;
    disabled?: boolean;
  }) => (
    <button type="button" onClick={onClick} disabled={disabled}>
      {children}
    </button>
  ),
}));

const DELAY_MS = 6000;

let hook: ReturnType<typeof useDeferredDeleteCorrespondent>;

const Harness = () => {
  hook = useDeferredDeleteCorrespondent();
  return null;
};

// The store of the hook lives in its module. Each test uses new ids.
let count = 0;
const newCorrespondent = (): Correspondent =>
  ({
    id: `other-${++count}`,
    name: `Other ${count}`,
    email: `other${count}@example.com`,
  }) as Correspondent;

describe("useDeferredDeleteCorrespondent", () => {
  let container: HTMLDivElement;
  let root: Root;

  const advance = async (ms: number) => {
    await act(async () => {
      vi.advanceTimersByTime(ms);
    });
  };

  /** The toast element of React-Toastify that shows *text*. */
  const toastOf = (text: string) => {
    const element = [...container.querySelectorAll<HTMLElement>(".Toastify__toast")].find((toast) =>
      toast.textContent?.includes(text),
    );
    if (!element) throw new Error(`No toast shows ${text}`);
    return element;
  };

  const undoButtonOf = (text: string) => toastOf(text).querySelector("button")!;

  const remove = async (correspondent: Correspondent) => {
    await act(async () => hook.remove(correspondent));
  };

  beforeAll(() => {
    (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  });

  beforeEach(async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "performance"] });
    vi.mocked(correspondentsDestroy)
      .mockReset()
      .mockResolvedValue({} as never);
    invalidate.mockReset();
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
    await act(async () => {
      root.render(
        <>
          <Toaster />
          <Harness />
        </>,
      );
    });
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.useRealTimers();
  });

  it("hides the row at once and deletes it after the countdown", async () => {
    const other = newCorrespondent();
    await remove(other);

    expect(hook.hidden.has(other.id)).toBe(true);
    expect(toastOf(other.name).textContent).toContain(
      `contacts.otherContacts.deleted:${other.name}`,
    );
    expect(correspondentsDestroy).not.toHaveBeenCalled();

    await advance(DELAY_MS);

    expect(correspondentsDestroy).toHaveBeenCalledExactlyOnceWith(other.id);
    expect(invalidate).toHaveBeenCalled();
    expect(hook.hidden.has(other.id)).toBe(true);
  });

  it("does not delete after undo", async () => {
    const other = newCorrespondent();
    await remove(other);

    await act(async () => undoButtonOf(other.name).click());
    await advance(DELAY_MS * 2);

    expect(correspondentsDestroy).not.toHaveBeenCalled();
    expect(hook.hidden.has(other.id)).toBe(false);
  });

  it("disables undo when the delete starts", async () => {
    const other = newCorrespondent();
    await remove(other);
    expect(undoButtonOf(other.name).disabled).toBe(false);

    await advance(DELAY_MS);

    expect(undoButtonOf(other.name).disabled).toBe(true);
  });

  it("pauses while the pointer is on the toast", async () => {
    const other = newCorrespondent();
    await remove(other);
    const toast = toastOf(other.name);

    await advance(1000);
    act(() => {
      toast.dispatchEvent(new MouseEvent("mouseenter"));
    });
    await advance(DELAY_MS * 2);
    expect(correspondentsDestroy).not.toHaveBeenCalled();

    act(() => {
      toast.dispatchEvent(new MouseEvent("mouseleave"));
    });
    await advance(DELAY_MS - 1000 - 1);
    expect(correspondentsDestroy).not.toHaveBeenCalled();
    await advance(1);
    expect(correspondentsDestroy).toHaveBeenCalledTimes(1);
  });

  it("pauses while the focus is on the toast", async () => {
    const other = newCorrespondent();
    await remove(other);
    const toast = toastOf(other.name);

    act(() => {
      toast.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
    });
    await advance(DELAY_MS * 2);
    expect(correspondentsDestroy).not.toHaveBeenCalled();

    act(() => {
      toast.dispatchEvent(new FocusEvent("focusout", { bubbles: true, relatedTarget: null }));
    });
    await advance(DELAY_MS);
    expect(correspondentsDestroy).toHaveBeenCalledTimes(1);
  });

  it("stays paused while the pointer or the focus is on the toast", async () => {
    const other = newCorrespondent();
    await remove(other);
    const toast = toastOf(other.name);

    act(() => {
      toast.dispatchEvent(new MouseEvent("mouseenter"));
      toast.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
      toast.dispatchEvent(new MouseEvent("mouseleave"));
    });
    await advance(DELAY_MS * 2);
    expect(correspondentsDestroy).not.toHaveBeenCalled();
  });

  it("shows the row again when the delete fails", async () => {
    vi.mocked(correspondentsDestroy).mockRejectedValue(new Error("network"));
    const other = newCorrespondent();
    await remove(other);

    await advance(DELAY_MS);

    expect(hook.hidden.has(other.id)).toBe(false);
    expect(container.textContent).toContain(`contacts.otherContacts.deleteFailed:${other.name}`);
  });

  it("shows a new toast for a new delete after undo", async () => {
    const other = newCorrespondent();
    await remove(other);
    await act(async () => undoButtonOf(other.name).click());

    await remove(other);
    const toasts = [...container.querySelectorAll(".Toastify__toast")].filter((toast) =>
      toast.textContent?.includes(other.name),
    );
    expect(toasts).toHaveLength(2);
    expect(toasts[1].querySelector("button")!.disabled).toBe(false);

    await advance(DELAY_MS);

    expect(correspondentsDestroy).toHaveBeenCalledExactlyOnceWith(other.id);
  });
});
