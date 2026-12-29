/**
 * A list of addresses pasted in the member search: who it adds to the group,
 * and what it leaves out.
 */

import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@gouvfr-lasuite/ui-components";
import { Checkmark, Minus, Warning } from "@gouvfr-lasuite/ui-components/icons";
import { errorToString } from "@/features/api/APIError";
import { addErrorToast, addToast, ToasterItem } from "@/features/ui/components/toaster/Toaster";
import type { EmailList } from "../../emailList";
import { useAddContactToGroup } from "../../hooks/useContactsQueries";
import type { ContactGroup, ContactListItem } from "../../types";

/** The most contacts the server takes in one request. */
const MAX_PEOPLE = 1000;

const MAX_SHOWN = 3;

interface PastedListProps {
  group: ContactGroup;
  members: ContactListItem[];
  list: EmailList;
  onClose: () => void;
}

const Line = ({
  kind,
  title,
  children,
}: {
  kind: "add" | "skip" | "warning";
  title: string;
  children?: ReactNode;
}) => (
  <li className={`pasted-list__line pasted-list__line--${kind}`}>
    {kind === "add" && <Checkmark size={20} aria-hidden="true" />}
    {kind === "skip" && <Minus size={20} aria-hidden="true" />}
    {kind === "warning" && <Warning size={20} aria-hidden="true" />}
    <div>
      <p className="pasted-list__title">{title}</p>
      {children && <p className="pasted-list__detail">{children}</p>}
    </div>
  </li>
);

export const PastedList = ({ group, members, list, onClose }: PastedListProps) => {
  const { t } = useTranslation();
  const addToGroup = useAddContactToGroup();
  const addButtonRef = useRef<HTMLButtonElement & HTMLAnchorElement>(null);
  const [notInDirectory, setNotInDirectory] = useState<string[]>([]);

  const memberEmails = new Set(
    members.flatMap(({ emails }) => (emails ?? []).map(({ value }) => value.trim().toLowerCase())),
  );
  const people = list.people.filter(({ email }) => !memberEmails.has(email.toLowerCase()));
  const memberCount = list.people.length - people.length;
  const isTooLong = people.length > MAX_PEOPLE;

  useEffect(() => {
    addButtonRef.current?.focus();
  }, [list]);

  const summarize = (values: string[]) => {
    const shown = values.slice(0, MAX_SHOWN).join(", ");
    const count = values.length - MAX_SHOWN;
    return count > 0 ? t("contacts.groups.paste.andOthers", { shown, count }) : shown;
  };

  const add = () =>
    addToGroup.mutate(
      { id: group.id, data: { contacts: people } },
      {
        onError: (error) => addErrorToast(errorToString(error as Error)),
        onSuccess: ({ data }) => {
          const addedCount = data.results.filter(({ outcome }) => outcome === "added").length;
          const missing = people
            .filter((_, index) => data.results[index].outcome === "not_in_directory")
            .map(({ email }) => email);
          if (addedCount > 0 || missing.length === 0) {
            addToast(
              <ToasterItem type={addedCount > 0 ? "success" : "info"}>
                <span>{t("contacts.groups.paste.added", { count: addedCount })}</span>
              </ToasterItem>,
            );
          }
          if (missing.length > 0) setNotInDirectory(missing);
          else onClose();
        },
      },
    );

  if (notInDirectory.length > 0) {
    return (
      <div className="pasted-list" role="status" data-testid="group-paste-missing">
        <ul className="pasted-list__lines">
          <Line
            kind="warning"
            title={t("contacts.groups.paste.notInDirectory", { count: notInDirectory.length })}
          >
            {notInDirectory.join(", ")}
          </Line>
        </ul>
        <div className="pasted-list__actions">
          <Button size="small" color="brand" variant="secondary" onClick={onClose}>
            {t("contacts.groups.paste.close")}
          </Button>
        </div>
      </div>
    );
  }

  const skipped = [
    memberCount > 0 && t("contacts.groups.paste.alreadyMembers", { count: memberCount }),
    list.duplicateCount > 0 &&
      t("contacts.groups.paste.duplicates", { count: list.duplicateCount }),
  ].filter(Boolean);

  return (
    <div
      className="pasted-list"
      role="group"
      aria-label={t("contacts.groups.paste.label")}
      data-testid="group-paste"
      onKeyDown={(event) => {
        if (event.key === "Escape" && !addToGroup.isPending) onClose();
      }}
    >
      <ul className="pasted-list__lines">
        {people.length > 0 && !isTooLong && (
          <Line kind="add" title={t("contacts.groups.paste.toAdd", { count: people.length })}>
            {summarize(people.map(({ name, email }) => name ?? email))}
          </Line>
        )}
        {isTooLong && (
          <Line
            kind="warning"
            title={t("contacts.groups.paste.tooLong", { count: people.length, max: MAX_PEOPLE })}
          />
        )}
        {skipped.length > 0 && <Line kind="skip" title={skipped.join(", ")} />}
        {list.unreadable.length > 0 && (
          <Line
            kind="warning"
            title={t("contacts.groups.paste.unreadable", { count: list.unreadable.length })}
          >
            {summarize(list.unreadable.map((text) => `« ${text} »`))}
          </Line>
        )}
      </ul>
      {group.is_org_group && people.length > 0 && !isTooLong && (
        <p className="pasted-list__note">{t("contacts.groups.paste.sharedNote")}</p>
      )}
      <div className="pasted-list__actions">
        <Button
          size="small"
          color="brand"
          variant="secondary"
          disabled={addToGroup.isPending}
          onClick={onClose}
        >
          {t("contacts.groups.paste.cancel")}
        </Button>
        {people.length > 0 && !isTooLong && (
          <Button
            ref={addButtonRef}
            size="small"
            color="brand"
            disabled={addToGroup.isPending}
            onClick={add}
            data-testid="group-paste-add"
          >
            {t("contacts.groups.paste.confirm", { count: people.length })}
          </Button>
        )}
      </div>
    </div>
  );
};
