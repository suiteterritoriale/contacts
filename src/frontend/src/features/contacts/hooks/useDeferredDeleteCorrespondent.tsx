import { useEffect, useRef, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "react-toastify";
import { Button } from "@gouvfr-lasuite/ui-components";
import { correspondentsDestroy } from "@/features/api/gen/correspondents/correspondents";
import type { Correspondent } from "@/features/api/gen/models";
import { addErrorToast, addToast, ToasterItem } from "@/features/ui/components/toaster/Toaster";
import { countdown, type Countdown } from "../countdown";
import { useInvalidate } from "./useContactsQueries";

const UNDO_DELAY_MS = 6000;

// The delete attempts, by correspondent id:
// - A toast id: the user can undo the delete with this toast.
// - `null`: the countdown ended. The row stays hidden, also in stale lists.
// - No entry: the row shows.
// The store lives outside the page. Thus a row stays hidden when the user
// leaves the page and comes back.
let attempts: ReadonlyMap<string, string | null> = new Map();
const listeners = new Set<() => void>();

const update = (change: (next: Map<string, string | null>) => void) => {
  const next = new Map(attempts);
  change(next);
  attempts = next;
  listeners.forEach((listener) => listener());
};

const setAttempt = (id: string, toastId: string | null) => update((next) => next.set(id, toastId));

const clearAttempt = (id: string) => update((next) => next.delete(id));

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

const getAttempts = () => attempts;

// Each delete gets its own toast id. React-Toastify ignores a new toast
// with the id of a toast that still closes.
let toastCount = 0;

// Compare the toast id, not only the presence of an attempt. An earlier
// toast can still close after the user undoes a delete and deletes the same
// correspondent again.
const isPending = (id: string, toastId: string) => attempts.get(id) === toastId;

const undo = (id: string, toastId: string, timer: Countdown) => {
  if (!isPending(id, toastId)) return;
  timer.stop();
  clearAttempt(id);
  toast.dismiss(toastId);
};

/**
 * The content of the undo toast. "Undo" is disabled when the countdown ends.
 * The countdown pauses while the pointer or the focus is on the toast.
 */
const UndoToast = ({
  id,
  name,
  toastId,
  timer,
}: {
  id: string;
  name: string;
  toastId: string;
  timer: Countdown;
}) => {
  const { t } = useTranslation();
  const pending = useSyncExternalStore(subscribe, () => isPending(id, toastId));
  const ref = useRef<HTMLDivElement>(null);

  // Listen on the toast element of React-Toastify. Its Alt+T shortcut gives
  // the focus to that element, and not to an element of this content.
  useEffect(() => {
    const element = ref.current?.closest<HTMLElement>(".Toastify__toast");
    if (!element) return;
    let hover = false;
    let focus = false;
    const sync = () => (hover || focus ? timer.pause() : timer.play());
    const controller = new AbortController();
    const { signal } = controller;
    element.addEventListener(
      "mouseenter",
      () => {
        hover = true;
        sync();
      },
      { signal },
    );
    element.addEventListener(
      "mouseleave",
      () => {
        hover = false;
        sync();
      },
      { signal },
    );
    element.addEventListener(
      "focusin",
      () => {
        focus = true;
        sync();
      },
      { signal },
    );
    element.addEventListener(
      "focusout",
      (event) => {
        focus = element.contains(event.relatedTarget as Node | null);
        sync();
      },
      { signal },
    );
    return () => controller.abort();
  }, [timer]);

  return (
    <ToasterItem ref={ref}>
      <span>{t("contacts.otherContacts.deleted", { name })}</span>
      <Button
        className="suite__toaster__item__action"
        size="small"
        color="brand"
        variant="tertiary"
        disabled={!pending}
        data-testid={`undo-delete-other-${id}`}
        onClick={() => undo(id, toastId, timer)}
      >
        {t("contacts.otherContacts.undo")}
      </Button>
    </ToasterItem>
  );
};

/**
 * Delete a correspondent after a delay, so that the user can undo it.
 *
 * `remove` hides the row at once and starts an undo countdown. The
 * countdown pauses while the pointer or the focus is on the toast. When the
 * countdown ends, the toast closes and the delete request starts.
 *
 * "Undo" or a failed request shows the row again. A deleted row stays
 * hidden in stale lists. If the tab closes before the countdown ends, the
 * delete does not occur. `hidden` holds the ids of the rows to hide.
 */
export const useDeferredDeleteCorrespondent = () => {
  const { t } = useTranslation();
  const invalidate = useInvalidate();
  const hidden = useSyncExternalStore(subscribe, getAttempts);

  const commit = async (id: string, name: string) => {
    setAttempt(id, null);
    try {
      await correspondentsDestroy(id);
    } catch {
      clearAttempt(id);
      addErrorToast(t("contacts.otherContacts.deleteFailed", { name }));
    }
    invalidate();
  };

  const remove = (correspondent: Correspondent) => {
    const { id } = correspondent;
    const name = correspondent.name || correspondent.email;
    const toastId = `delete-other-${id}-${++toastCount}`;
    const timer = countdown(UNDO_DELAY_MS, () => {
      if (!isPending(id, toastId)) return;
      toast.dismiss(toastId);
      void commit(id, name);
    });
    setAttempt(id, toastId);
    addToast(<UndoToast id={id} name={name} toastId={toastId} timer={timer} />, {
      toastId,
      // React-Toastify can start its timer again when the entry animation
      // ends. Thus our countdown closes the toast. Only the countdown and
      // "Undo" can close it, because the toast must not close while the
      // countdown pauses.
      autoClose: false,
      closeOnClick: false,
      draggable: false,
    });
    timer.play();
  };

  return { hidden, remove };
};
