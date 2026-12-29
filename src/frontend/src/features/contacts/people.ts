/** The people picked to join a group, before the server adds them. */

import type { GroupContactRequest } from "@/features/api/gen/models";
import type { ListedPerson } from "./emailList";
import type { ContactListItem } from "./types";

export interface Person {
  /** What identifies the person in the list. */
  key: string;
  label: string;
  /** The contact of the person, when it is known. */
  contactId?: string;
  /** Lowercase. */
  emails: string[];
  /** What the server gets for this person. */
  entry: GroupContactRequest;
}

type KnownContact = Pick<ContactListItem, "id" | "display_name"> & {
  emails?: { value: string }[];
};

const emailsOf = (contact: { emails?: { value: string }[] }) =>
  (contact.emails ?? []).map(({ value }) => value.trim().toLowerCase());

export const personOfContact = (contact: KnownContact): Person => ({
  key: contact.id,
  label: contact.display_name,
  contactId: contact.id,
  emails: emailsOf(contact),
  entry: { id: contact.id },
});

export const personOfEmail = ({ email, name }: ListedPerson): Person => ({
  key: email.toLowerCase(),
  label: name ?? email,
  emails: [email.toLowerCase()],
  entry: { email, name },
});

/** Someone known by a name only. The server creates their contact. */
export const personOfName = (name: string): Person => ({
  key: `name:${name.toLowerCase()}`,
  label: name,
  emails: [],
  entry: { name },
});

/**
 * A test of whether a person is among *others*. Two contacts can share an address, such
 * as the one of a service. Someone known by an address only is anyone with it.
 */
export const isAmong = (others: Person[]) => {
  const ids = new Set(others.map(({ contactId }) => contactId));
  const keys = new Set(others.map(({ key }) => key));
  const emails = new Set(others.flatMap((person) => person.emails));
  const bareEmails = new Set(
    others.filter(({ contactId }) => !contactId).flatMap((person) => person.emails),
  );
  return (person: Person) =>
    person.contactId
      ? ids.has(person.contactId) || person.emails.some((email) => bareEmails.has(email))
      : keys.has(person.key) || person.emails.some((email) => emails.has(email));
};

/** The people of *added* to append to *picked*, and how many are left out. */
export const newPeople = (added: Person[], picked: Person[], members: KnownContact[]) => {
  const isMember = isAmong(members.map(personOfContact));
  const isPicked = isAmong(picked);
  const others = added.filter((person) => !isMember(person));
  const people = others.filter((person) => !isPicked(person));
  return {
    people,
    memberCount: added.length - others.length,
    pickedCount: others.length - people.length,
  };
};
