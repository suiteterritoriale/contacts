import { useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "react-toastify";
import { Button } from "@gouvfr-lasuite/ui-components";
import { correspondentsDestroy } from "@/features/api/gen/correspondents/correspondents";
import type { Correspondent } from "@/features/api/gen/models";
import { addErrorToast, addToast, ToasterItem } from "@/features/ui/components/toaster/Toaster";
import { useInvalidate } from "./useContactsQueries";

const UNDO_DELAY_MS = 6000;

// The ids of the correspondents that wait for their delete, or that are
// deleted. A deleted id stays in the set: a stale list can still hold it,
// and the server never gives the same id to a new correspondent. The set
// lives outside the page. Thus a row stays hidden when the user leaves the
// page and comes back.
let hiddenIds: ReadonlySet<string> = new Set();
const listeners = new Set<() => void>();

const setHidden = (id: string, isHidden: boolean) => {
  const next = new Set(hiddenIds);
  if (isHidden) next.add(id);
  else next.delete(id);
  hiddenIds = next;
  listeners.forEach((listener) => listener());
};

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

const getHidden = () => hiddenIds;

/**
 * Delete a correspondent after an undo toast closes.
 *
 * `remove` hides the correspondent at once and shows the toast. After a
 * delay, the toast closes and the delete request starts, unless the user
 * clicked "Undo". If the tab closes first, the correspondent stays.
 * `hidden` holds the ids of the correspondents that the list must not show.
 */
export const useDeferredDeleteCorrespondent = () => {
  const { t } = useTranslation();
  const invalidate = useInvalidate();
  const hidden = useSyncExternalStore(subscribe, getHidden);

  const commit = async (id: string, name: string) => {
    try {
      await correspondentsDestroy(id);
    } catch {
      setHidden(id, false);
      addErrorToast(t("contacts.otherContacts.deleteFailed", { name }));
    }
    invalidate();
  };

  const remove = (correspondent: Correspondent) => {
    const { id } = correspondent;
    const name = correspondent.name || correspondent.email;
    let committed = false;
    setHidden(id, true);
    // A timer of its own starts the delete. The toast can close without its
    // onClose callback, for example when its container unmounts.
    const timer = window.setTimeout(() => {
      committed = true;
      toast.dismiss(toastId);
      void commit(id, name);
    }, UNDO_DELAY_MS);
    const toastId = addToast(
      <ToasterItem>
        <span>{t("contacts.otherContacts.deleted", { name })}</span>
        <Button
          className="suite__toaster__item__action"
          size="small"
          color="brand"
          variant="tertiary"
          data-testid={`undo-delete-other-${id}`}
          onClick={() => {
            // The button stays visible while the toast closes.
            if (committed) return;
            window.clearTimeout(timer);
            setHidden(id, false);
            toast.dismiss(toastId);
          }}
        >
          {t("contacts.otherContacts.undo")}
        </Button>
      </ToasterItem>,
      { autoClose: false },
    );
  };

  return { hidden, remove };
};
