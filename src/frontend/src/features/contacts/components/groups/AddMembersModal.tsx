/** Add people to a group: contacts, email addresses or a pasted list. */

import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "@tanstack/react-router";
import {
  Alert,
  Button,
  Modal,
  ModalSize,
  Spinner,
  VariantType,
} from "@gouvfr-lasuite/ui-components";
import { errorToString } from "@/features/api/APIError";
import { useAuth } from "@/features/auth/Auth";
import { addToast, ToasterItem } from "@/features/ui/components/toaster/Toaster";
import {
  useAddContactToGroup,
  useAddMeCard,
  useGroupContacts,
} from "../../hooks/useContactsQueries";
import { newPeople, personOfContact, personOfEmail, type Person } from "../../people";
import type { ContactGroup } from "../../types";
import { contactDraftOf } from "../../utils";
import { ContactFormModal } from "../contact-form/ContactFormModal";
import { PeoplePicker } from "./PeoplePicker";

/** The most contacts the server takes in one request. */
const MAX_PEOPLE = 1000;

interface AddMembersModalProps {
  isOpen: boolean;
  group: ContactGroup;
  onClose: () => void;
}

export const AddMembersModal = ({ isOpen, group, onClose }: AddMembersModalProps) => {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { user } = useAuth();
  const addToGroup = useAddContactToGroup();
  const { contacts: members, isLoading: membersLoading } = useGroupContacts(group.id);
  const { card, isLoading: cardLoading } = useAddMeCard(group.id, true);
  const [people, setPeople] = useState<Person[]>([]);
  const [newContactQuery, setNewContactQuery] = useState<string | null>(null);
  const [notInDirectory, setNotInDirectory] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  // The address of the user gives their own card, or creates it. A shared
  // group takes only the card that the directory has.
  let me = card && personOfContact(card);
  if (user?.email && (card || !group.is_org_group)) {
    const account = personOfEmail({ email: user.email, name: user.full_name || undefined });
    me = me ? { ...me, entry: { email: user.email } } : account;
  }

  const notifyAdded = (addedCount: number, createdCount: number, createdId: string | null) => {
    const { label } = people[0];
    let message = t("contacts.groups.addPeople.added", { count: addedCount });
    if (addedCount === 0) message = t("contacts.groups.addPeople.noneAdded");
    else if (people.length === 1) message = t("contacts.groups.added", { name: label });
    if (createdCount > 0) {
      message += ` ${t("contacts.groups.addPeople.created", { count: createdCount })}`;
    }
    addToast(
      <ToasterItem type={addedCount > 0 ? "success" : "info"}>
        <span>{message}</span>
        {createdId && (
          <Button
            className="suite__toaster__item__action"
            size="small"
            color="brand"
            variant="tertiary"
            onClick={() =>
              void navigate({ to: "/contacts/{-$contactId}", params: { contactId: createdId } })
            }
          >
            {t("contacts.groups.completeCard")}
          </Button>
        )}
      </ToasterItem>,
    );
  };

  const handleAdd = async () => {
    setError(null);
    try {
      const { data } = await addToGroup.mutateAsync({
        id: group.id,
        data: { contacts: people.map(({ entry }) => entry) },
      });
      const addedCount = data.results.filter(({ outcome }) => outcome === "added").length;
      const missing = people
        .filter((_, index) => data.results[index].outcome === "not_in_directory")
        .map(({ emails }) => emails[0]);
      const [first] = data.results;
      if (addedCount > 0 || missing.length === 0) {
        const createdCount = data.results.filter(({ created }) => created).length;
        const createdId = people.length === 1 && first.created ? first.contact_id : null;
        notifyAdded(addedCount, createdCount, createdId);
      }
      if (missing.length > 0) setNotInDirectory(missing);
      else onClose();
    } catch (err) {
      setError(errorToString(err as Error));
    }
  };

  const isDone = notInDirectory.length > 0;
  const isTooLong = people.length > MAX_PEOPLE;
  // A pasted list is not lost to a click beside the modal.
  const canDismiss = isDone || people.length === 0;

  return (
    <>
      <Modal
        isOpen={isOpen}
        onClose={onClose}
        size={ModalSize.LARGE}
        closeOnEsc={canDismiss}
        closeOnClickOutside={canDismiss}
        preventClose={addToGroup.isPending}
        title={t("contacts.groups.addMembers")}
        rightActions={
          isDone ? (
            <Button onClick={onClose}>{t("contacts.groups.addPeople.close")}</Button>
          ) : (
            <>
              <Button
                color="neutral"
                variant="secondary"
                disabled={addToGroup.isPending}
                onClick={onClose}
              >
                {t("common.cancel")}
              </Button>
              <Button
                disabled={people.length === 0 || isTooLong || addToGroup.isPending}
                onClick={() => void handleAdd()}
                data-testid="add-members-confirm"
              >
                {people.length > 0
                  ? t("contacts.groups.addPeople.confirm", { count: people.length })
                  : t("contacts.groups.addPeople.confirmNone")}
              </Button>
            </>
          )
        }
      >
        <div className="add-members">
          <p className="add-members__group">{group.name}</p>
          {error && <Alert type={VariantType.ERROR}>{error}</Alert>}
          {isTooLong && (
            <Alert type={VariantType.WARNING}>
              {t("contacts.groups.addPeople.tooLong", { count: people.length, max: MAX_PEOPLE })}
            </Alert>
          )}
          {isDone && (
            <div data-testid="add-members-missing">
              <Alert type={VariantType.WARNING}>
                {t("contacts.groups.addPeople.notInDirectory", { count: notInDirectory.length })}
              </Alert>
              <ul className="add-members__missing">
                {notInDirectory.map((email) => (
                  <li key={email}>{email}</li>
                ))}
              </ul>
            </div>
          )}
          {!isDone && (membersLoading || cardLoading) && <Spinner />}
          {!isDone && !membersLoading && !cardLoading && (
            <>
              <PeoplePicker
                people={people}
                onChange={setPeople}
                members={members}
                me={me}
                isOrgGroup={!!group.is_org_group}
                onCreateContact={setNewContactQuery}
              />
              {/* Only the server knows which addresses have a contact. */}
              {!group.is_org_group && people.some(({ contactId }) => !contactId) && (
                <p className="add-members__note" role="status">
                  {t("contacts.groups.addPeople.createdNote")}
                </p>
              )}
              {group.is_org_group && (
                <p className="add-members__note">{t("contacts.groups.addPeople.sharedNote")}</p>
              )}
            </>
          )}
        </div>
      </Modal>
      {newContactQuery !== null && (
        <ContactFormModal
          isOpen
          contact={null}
          draft={contactDraftOf(newContactQuery)}
          onClose={() => setNewContactQuery(null)}
          onSaved={(saved) =>
            setPeople((current) => [
              ...current,
              ...newPeople([personOfContact(saved)], current, members).people,
            ])
          }
        />
      )}
    </>
  );
};
