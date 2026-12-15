import { useEffect, useRef, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "react-toastify";
import { Button } from "@gouvfr-lasuite/ui-components";
import { correspondentsDestroy } from "@/features/api/gen/correspondents/correspondents";
import type { Correspondent } from "@/features/api/gen/models";
import { addErrorToast, addToast, ToasterItem } from "@/features/ui/components/toaster/Toaster";
import { useInvalidate } from "./useContactsQueries";

const UNDO_DELAY_MS = 6000;

/**
 * The state of a correspondent that the user deleted:
 * - `pending`: the toast shows, and the user can undo the delete.
 * - `deleting`: the delete request runs. The user cannot undo it.
 * - `deleted`: the server deleted it. A stale list can still hold its id,
 *   and the server never gives the same id to a new correspondent.
 */
type DeleteState = "pending" | "deleting" | "deleted";

/** A delete of one correspondent, and the toast that can undo it. */
type Attempt = { state: DeleteState; toastId: string };

// The attempts live outside the page. Thus a row stays hidden when the user
// leaves the page and comes back.
let attempts: ReadonlyMap<string, Attempt> = new Map();
const listeners = new Set<() => void>();

const setAttempt = (id: string, attempt: Attempt | null) => {
  const next = new Map(attempts);
  if (attempt) next.set(id, attempt);
  else next.delete(id);
  attempts = next;
  listeners.forEach((listener) => listener());
};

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

/** Whether *toastId* belongs to the current attempt, and the attempt waits. */
const isPending = (id: string, toastId: string) => {
  const attempt = attempts.get(id);
  return attempt?.state === "pending" && attempt.toastId === toastId;
};

/**
 * A timer that can pause. The toast does not run the countdown, because
 * React-Toastify starts its own timer again after some events, for example
 * at the end of the entry animation.
 */
type Countdown = { play: () => void; pause: () => void; stop: () => void };

const countdown = (delay: number, onEnd: () => void): Countdown => {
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
      startedAt = Date.now();
      handle = window.setTimeout(onEnd, remaining);
    },
    pause: () => {
      if (handle === undefined) return;
      stop();
      remaining -= Date.now() - startedAt;
    },
    stop,
  };
};

const undo = (id: string, toastId: string, timer: Countdown) => {
  if (!isPending(id, toastId)) return;
  timer.stop();
  setAttempt(id, null);
  toast.dismiss(toastId);
};

/**
 * The content of the undo toast. "Undo" is disabled when the delete starts.
 * The countdown stops while the pointer or the focus is on the toast.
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
    const onEnter = () => {
      hover = true;
      sync();
    };
    const onLeave = () => {
      hover = false;
      sync();
    };
    const onFocusIn = () => {
      focus = true;
      sync();
    };
    const onFocusOut = (event: FocusEvent) => {
      focus = element.contains(event.relatedTarget as Node | null);
      sync();
    };
    element.addEventListener("mouseenter", onEnter);
    element.addEventListener("mouseleave", onLeave);
    element.addEventListener("focusin", onFocusIn);
    element.addEventListener("focusout", onFocusOut);
    return () => {
      element.removeEventListener("mouseenter", onEnter);
      element.removeEventListener("mouseleave", onLeave);
      element.removeEventListener("focusin", onFocusIn);
      element.removeEventListener("focusout", onFocusOut);
    };
  }, [timer]);

  return (
    <div ref={ref}>
      <ToasterItem>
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
    </div>
  );
};

/**
 * Delete a correspondent after an undo toast closes.
 *
 * `remove` hides the correspondent at once and shows the toast. When the
 * countdown ends, the toast closes and the delete request starts, unless the
 * user clicked "Undo".
 * If the tab closes first, the correspondent stays. `hidden` holds the ids
 * of the correspondents that the list must not show.
 */
export const useDeferredDeleteCorrespondent = () => {
  const { t } = useTranslation();
  const invalidate = useInvalidate();
  const hidden = useSyncExternalStore(subscribe, getAttempts);

  const commit = async (id: string, name: string, toastId: string) => {
    setAttempt(id, { state: "deleting", toastId });
    try {
      await correspondentsDestroy(id);
      setAttempt(id, { state: "deleted", toastId });
    } catch {
      setAttempt(id, null);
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
      void commit(id, name, toastId);
    });
    setAttempt(id, { state: "pending", toastId });
    addToast(<UndoToast id={id} name={name} toastId={toastId} timer={timer} />, {
      toastId,
      autoClose: false,
      // Only the countdown and "Undo" close the toast. Else the toast could
      // unmount while the countdown pauses.
      closeOnClick: false,
      draggable: false,
    });
    timer.play();
  };

  return { hidden, remove };
};
