/**
 * A field that picks people: search a contact, type an email address or
 * paste a list. The people picked show as chips, and the field grows with
 * them.
 */

import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Minus, UserAdd, Warning, XMark } from "@gouvfr-lasuite/ui-components/icons";
import { isEmailList, parseEmailList } from "../../emailList";
import { useContactsList } from "../../hooks/useContactsQueries";
import { isAmong, newPeople, personOfContact, personOfEmail, type Person } from "../../people";
import type { ContactListItem } from "../../types";
import { canJoinGroup, contactMatches, hasEmail, isEmail } from "../../utils";
import { ContactAvatar } from "../avatar/ContactAvatar";

const MAX_CANDIDATES = 5;
const MAX_SHOWN = 3;

interface PeoplePickerProps {
  people: Person[];
  onChange: (people: Person[]) => void;
  /** The people already in the group. */
  members: ContactListItem[];
  /** The user, offered first. Null when they cannot join. */
  me: Person | null;
  isOrgGroup: boolean;
  /** Offers to create the contact for a name or a phone number nobody has. */
  onCreateContact: (query: string) => void;
}

interface Suggestion {
  key: string;
  avatar: ReactNode;
  title: string;
  detail?: string;
  testId: string;
  pick: () => void;
}

interface LeftOut {
  memberCount: number;
  duplicateCount: number;
  unreadable: string[];
}

export const PeoplePicker = ({
  people,
  onChange,
  members,
  me,
  isOrgGroup,
  onCreateContact,
}: PeoplePickerProps) => {
  const { t } = useTranslation();
  const id = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [isOpen, setIsOpen] = useState(false);
  const [highlighted, setHighlighted] = useState(0);
  const [leftOut, setLeftOut] = useState<LeftOut | null>(null);

  useEffect(() => {
    const handle = setTimeout(() => setDebouncedQuery(query.trim()), 200);
    return () => clearTimeout(handle);
  }, [query]);

  // Keep the input in view when the field is full and scrolls.
  useEffect(() => {
    inputRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [people.length]);

  const {
    contacts: results,
    isSuccess,
    isPlaceholderData,
  } = useContactsList({ q: debouncedQuery }, { enabled: !!debouncedQuery });

  const typed = query.trim();
  const isSettled = typed === debouncedQuery && (!typed || (isSuccess && !isPlaceholderData));

  const add = (added: Person[], unread: Omit<LeftOut, "memberCount"> | null = null) => {
    const { people: fresh, memberCount, pickedCount } = newPeople(added, people, members);
    if (fresh.length > 0) onChange([...people, ...fresh]);
    const duplicateCount = pickedCount + (unread?.duplicateCount ?? 0);
    const unreadable = unread?.unreadable ?? [];
    setLeftOut(
      memberCount + duplicateCount + unreadable.length > 0
        ? { memberCount, duplicateCount, unreadable }
        : null,
    );
    setQuery("");
    setHighlighted(0);
    setIsOpen(false);
    inputRef.current?.focus();
  };

  const suggestionOf = (
    person: Person,
    { title = person.label, detail, avatar }: Partial<Suggestion> = {},
  ): Suggestion => ({
    key: person.key,
    title,
    detail,
    avatar: avatar ?? <ContactAvatar name={person.label} />,
    testId: `person-${person.key}`,
    pick: () => add([person]),
  });

  const isMember = useMemo(() => isAmong(members.map(personOfContact)), [members]);
  const isPicked = useMemo(() => isAmong(people), [people]);
  const isFree = (person: Person) => !isMember(person) && !isPicked(person);

  const suggestions: Suggestion[] = [];
  const showMe =
    !!me &&
    isFree(me) &&
    (!debouncedQuery ||
      contactMatches(
        { display_name: me.label, emails: me.emails.map((value) => ({ value })) },
        debouncedQuery,
      ));
  if (showMe && me) {
    suggestions.push(
      suggestionOf(me, {
        title: t("contacts.groups.me", { name: me.label }),
        detail: me.emails[0],
      }),
    );
  }
  if (debouncedQuery) {
    const candidates = results.filter(
      (contact) =>
        canJoinGroup(contact, { is_org_group: isOrgGroup }) &&
        contact.id !== me?.contactId &&
        isFree(personOfContact(contact)),
    );
    suggestions.push(
      ...candidates.slice(0, MAX_CANDIDATES).map((contact) =>
        suggestionOf(personOfContact(contact), {
          detail: contact.emails?.[0]?.value,
          avatar: (
            <ContactAvatar
              name={contact.display_name}
              givenName={contact.given_name}
              familyName={contact.family_name}
              photo={contact.photo}
            />
          ),
        }),
      ),
    );
  }
  // A shared group takes only contacts of the directory: it creates none.
  if (typed && isSettled && !isOrgGroup && !showMe) {
    const person = personOfEmail({ email: typed });
    if (isEmail(typed)) {
      if (isFree(person) && !results.some((contact) => hasEmail(contact, typed))) {
        suggestions.push(suggestionOf(person));
      }
    } else if (results.length === 0 && !typed.includes("@")) {
      suggestions.push({
        key: "create",
        avatar: <UserAdd size={32} />,
        title: t("contacts.groups.createContact", { name: typed }),
        detail: t("contacts.groups.createContactHint"),
        testId: "person-create",
        pick: () => {
          onCreateContact(typed);
          setQuery("");
          setIsOpen(false);
        },
      });
    }
  }
  const isEmpty = !!typed && isSettled && suggestions.length === 0;
  const isShown = isOpen && (suggestions.length > 0 || isEmpty);
  const active = isShown ? suggestions[Math.min(highlighted, suggestions.length - 1)] : undefined;

  const onKeyDown = (event: React.KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "Escape" && isShown) {
      // It closes the suggestions, and not the modal.
      event.stopPropagation();
      setIsOpen(false);
    } else if ((event.key === "ArrowDown" || event.key === "ArrowUp") && suggestions.length > 0) {
      event.preventDefault();
      if (!isShown) return setIsOpen(true);
      const step = event.key === "ArrowDown" ? 1 : -1;
      setHighlighted((highlighted + step + suggestions.length) % suggestions.length);
    } else if (["Enter", ",", ";", " "].includes(event.key) && isEmail(typed)) {
      // The server finds the contact, so there is no need to wait for the
      // search.
      event.preventDefault();
      add([personOfEmail({ email: typed })]);
    } else if (event.key === "Enter") {
      event.preventDefault();
      if (isSettled) active?.pick();
    } else if (event.key === "Backspace" && !query && people.length > 0) {
      onChange(people.slice(0, -1));
    }
  };

  const skipped = [
    leftOut?.memberCount &&
      t("contacts.groups.addPeople.alreadyMembers", { count: leftOut.memberCount }),
    leftOut?.duplicateCount &&
      t("contacts.groups.addPeople.duplicates", { count: leftOut.duplicateCount }),
  ].filter(Boolean);
  const unreadable = leftOut?.unreadable ?? [];
  const shown = unreadable
    .slice(0, MAX_SHOWN)
    .map((text) => `« ${text} »`)
    .join(", ");
  const hiddenCount = unreadable.length - MAX_SHOWN;

  return (
    <div className="people-picker">
      <label className="people-picker__label" htmlFor={`${id}-input`}>
        {t("contacts.groups.addPeople.label")}
      </label>
      <div className="people-picker__anchor">
        <div
          className="people-picker__field"
          onMouseDown={(event) => {
            // A click beside the chips goes to the input.
            if (event.target === inputRef.current) return;
            event.preventDefault();
            inputRef.current?.focus();
          }}
        >
          <ul className="people-picker__chips" aria-label={t("contacts.groups.addPeople.picked")}>
            {people.map((person) => (
              <li key={person.key} className="people-picker__chip" title={person.emails[0]}>
                <span className="people-picker__chip-label">{person.label}</span>
                <button
                  type="button"
                  aria-label={t("contacts.groups.addPeople.remove", { name: person.label })}
                  onClick={() => {
                    onChange(people.filter(({ key }) => key !== person.key));
                    inputRef.current?.focus();
                  }}
                >
                  <XMark size={16} aria-hidden="true" />
                </button>
              </li>
            ))}
            <li className="people-picker__entry">
              <input
                ref={inputRef}
                id={`${id}-input`}
                type="text"
                role="combobox"
                autoFocus
                autoComplete="off"
                aria-expanded={isShown}
                aria-controls={`${id}-list`}
                aria-autocomplete="list"
                aria-activedescendant={active && `${id}-${active.key}`}
                value={query}
                data-testid="people-input"
                onFocus={() => setIsOpen(true)}
                onClick={() => setIsOpen(true)}
                onBlur={() => {
                  setIsOpen(false);
                  // An address left in the field counts as picked.
                  if (!isEmail(typed)) return;
                  const person = personOfEmail({ email: typed });
                  if (isFree(person)) onChange([...people, person]);
                  setQuery("");
                }}
                onChange={(event) => {
                  setQuery(event.target.value);
                  setHighlighted(0);
                  setIsOpen(true);
                }}
                onPaste={(event) => {
                  const text = event.clipboardData.getData("text");
                  if (!isEmailList(text)) return;
                  event.preventDefault();
                  const list = parseEmailList(text);
                  add(list.people.map(personOfEmail), list);
                }}
                onKeyDown={onKeyDown}
              />
            </li>
          </ul>
        </div>
        {isShown && (
          <div
            className="people-picker__suggestions"
            // Keep the focus in the input on a click.
            onMouseDown={(event) => event.preventDefault()}
          >
            {isEmpty && (
              <p className="people-picker__empty" role="status">
                {results.length > 0
                  ? t("contacts.groups.addPeople.noOtherContact")
                  : t("contacts.groups.noContactFound")}
              </p>
            )}
            <ul id={`${id}-list`} role="listbox" aria-label={t("contacts.groups.addCandidates")}>
              {suggestions.map((suggestion, index) => (
                <li
                  key={suggestion.key}
                  id={`${id}-${suggestion.key}`}
                  role="option"
                  aria-selected={suggestion === active}
                  className="people-picker__suggestion"
                  data-testid={suggestion.testId}
                  onMouseEnter={() => setHighlighted(index)}
                  onClick={suggestion.pick}
                >
                  {suggestion.avatar}
                  <span className="member-row__body">
                    <span className="member-row__name">{suggestion.title}</span>
                    {suggestion.detail && (
                      <span className="member-row__email">{suggestion.detail}</span>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
      <div className="people-picker__notes" role="status">
        {skipped.length > 0 && (
          <p>
            <Minus size={20} aria-hidden="true" />
            {skipped.join(", ")}
          </p>
        )}
        {unreadable.length > 0 && (
          <p className="people-picker__warning" data-testid="people-unreadable">
            <Warning size={20} aria-hidden="true" />
            <span>
              {t("contacts.groups.addPeople.unreadable", { count: unreadable.length })}{" "}
              {hiddenCount > 0
                ? t("contacts.groups.addPeople.andOthers", { shown, count: hiddenCount })
                : shown}
            </span>
          </p>
        )}
      </div>
    </div>
  );
};
