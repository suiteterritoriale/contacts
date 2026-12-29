/**
 * Right pane of the groups page: the group card with its members, a
 * member search, and (on the user's own groups) adding and removing
 * members.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "@tanstack/react-router";
import { Button, DropdownMenu, Spinner } from "@gouvfr-lasuite/ui-components";
import {
  ArrowLeft,
  ChevronDown,
  Edit,
  More,
  Plus,
  Star,
  StarSlash,
  Trash,
  UserAdd,
  UserSearch,
} from "@gouvfr-lasuite/ui-components/icons";
import {
  useAddContactToGroup,
  useAddMeCard,
  useAddMeToGroup,
  useContactsList,
  useFavoriteGroup,
  useGroupContacts,
  useGroups,
  useRemoveContactFromGroup,
  useUnfavoriteGroup,
} from "../../hooks/useContactsQueries";
import { useAuth } from "@/features/auth/Auth";
import { addErrorToast, addToast, ToasterItem } from "@/features/ui/components/toaster/Toaster";
import { APIError, errorToString } from "@/features/api/APIError";
import { useContactsModals } from "../../modals";
import type { ContactGroup, ContactListItem } from "../../types";
import {
  addMeRow,
  canJoinGroup,
  contactDraftOf,
  contactMatches,
  hasEmail,
  isEmail,
} from "../../utils";
import { type EmailList, isEmailList, parseEmailList } from "../../emailList";
import { ContactAvatar } from "../avatar/ContactAvatar";
import { GroupIcon } from "./GroupIcon";
import { PastedList } from "./PastedList";

const MAX_CANDIDATES = 5;

const MemberRole = ({ group, member }: { group: ContactGroup; member: ContactListItem }) => {
  const { t } = useTranslation();
  const removeFromGroup = useRemoveContactFromGroup();
  const [isOpen, setIsOpen] = useState(false);

  if (!group.is_writable) return null;

  return (
    <DropdownMenu
      isOpen={isOpen}
      onOpenChange={setIsOpen}
      options={[
        {
          label: t("contacts.groups.removeMember"),
          icon: <Trash />,
          variant: "danger",
          callback: () => removeFromGroup.mutate({ id: group.id, contactId: member.id }),
        },
      ]}
    >
      <button
        type="button"
        className="member-row__role"
        aria-label={t("contacts.groups.memberActions", { name: member.display_name })}
        onClick={() => setIsOpen(!isOpen)}
      >
        {t("contacts.groups.roleMember")}
        <ChevronDown size={16} />
      </button>
    </DropdownMenu>
  );
};

/** The error codes of "add me" that have their own message. */
const ADD_ME_ERROR_CODES = ["missing_account_email", "missing_directory_card"];

/** The message for a failed "add me", in the language of the user. */
const addMeErrorMessage = (error: unknown, t: TFunction): string => {
  const code: unknown = error instanceof APIError ? error.data?.errors?.[0]?.code : undefined;
  if (typeof code === "string" && ADD_ME_ERROR_CODES.includes(code)) {
    return t(`contacts.groups.addMeErrors.${code}`);
  }
  return t("contacts.groups.addMeFailed");
};

/** Add the person with an email address to a group, and say what happened. */
const useAddEmailToGroup = (group: ContactGroup) => {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const addToGroup = useAddContactToGroup();

  const addEmail = (email: string) => {
    addToGroup.mutate(
      { id: group.id, data: { contacts: [{ email }] } },
      {
        onError: (error) => addErrorToast(errorToString(error as Error)),
        onSuccess: ({ data }) => {
          const { outcome, contact_id: contactId, created } = data.results[0];
          if (outcome === "not_in_directory") {
            addErrorToast(t("contacts.groups.notInDirectory", { email }));
            return;
          }
          addToast(
            <ToasterItem type={outcome === "added" ? "success" : "info"}>
              <span>
                {outcome === "added"
                  ? t("contacts.groups.added", { email })
                  : t("contacts.groups.alreadyMember", { email })}
              </span>
              {created && contactId && (
                <Button
                  className="suite__toaster__item__action"
                  size="small"
                  color="brand"
                  variant="tertiary"
                  onClick={() =>
                    void navigate({ to: "/contacts/{-$contactId}", params: { contactId } })
                  }
                >
                  {t("contacts.groups.completeCard")}
                </Button>
              )}
            </ToasterItem>,
          );
        },
      },
    );
  };
  return { addEmail, isPending: addToGroup.isPending };
};

const GroupCard = ({ group }: { group: ContactGroup }) => {
  const { t, i18n } = useTranslation();
  const { openModal } = useContactsModals();
  const favorite = useFavoriteGroup();
  const unfavorite = useUnfavoriteGroup();
  const addToGroup = useAddContactToGroup();
  const { addEmail, isPending: isAddingEmail } = useAddEmailToGroup(group);
  const addMe = useAddMeToGroup();
  const { user } = useAuth();
  const { contacts: members, isLoading } = useGroupContacts(group.id);
  const [menuOpen, setMenuOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [pastedList, setPastedList] = useState<EmailList | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [suggestionsOpen, setSuggestionsOpen] = useState(false);

  useEffect(() => {
    setQuery("");
    setPastedList(null);
  }, [group.id]);

  useEffect(() => {
    const handle = setTimeout(() => setDebouncedQuery(query.trim()), 200);
    return () => clearTimeout(handle);
  }, [query]);

  const {
    contacts: searchResults,
    isSuccess: isSearchDone,
    isPlaceholderData,
  } = useContactsList({ q: debouncedQuery }, { enabled: group.is_writable && !!debouncedQuery });
  const memberIds = useMemo(() => new Set(members.map((member) => member.id)), [members]);
  const { card: myCard, isLoading: myCardLoading } = useAddMeCard(group.id, group.is_writable);
  const me = addMeRow(myCard, group, user, memberIds);
  // The user is offered as a candidate when the search is empty, or when
  // the query matches their name or email address.
  const showMe =
    !!me &&
    group.is_writable &&
    !isLoading &&
    !myCardLoading &&
    (debouncedQuery ? contactMatches(me, debouncedQuery) : !query);
  const visibleMembers = query.trim()
    ? members.filter((member) => contactMatches(member, query.trim()))
    : members;
  const candidates =
    group.is_writable && debouncedQuery
      ? searchResults
          .filter(
            (contact) =>
              !memberIds.has(contact.id) &&
              canJoinGroup(contact, group) &&
              !(showMe && contact.id === myCard?.id),
          )
          .slice(0, MAX_CANDIDATES)
      : [];

  // A search that found nobody offers to add the person all the same. A
  // shared group takes only contacts of the directory, so it offers nothing.
  const typed = query.trim();
  const isSearchSettled =
    !!typed && typed === debouncedQuery && isSearchDone && !isPlaceholderData && !isLoading;
  const canAddUnknown = group.is_writable && !group.is_org_group && isSearchSettled && !showMe;
  const isTypedEmail = isEmail(typed);
  const showNewEmail =
    canAddUnknown &&
    isTypedEmail &&
    ![...members, ...searchResults].some((contact) => hasEmail(contact, typed));
  const showNewContact =
    canAddUnknown &&
    !isTypedEmail &&
    // An address that is not complete yet.
    !typed.includes("@") &&
    visibleMembers.length === 0 &&
    searchResults.length === 0;

  /** Go back to an empty search, with the focus and the members in view. */
  const clearSearch = () => {
    setQuery("");
    setPastedList(null);
    inputRef.current?.focus();
    setSuggestionsOpen(false);
  };

  const addTypedEmail = () => {
    if (!isTypedEmail || isAddingEmail) return;
    addEmail(typed);
    clearSearch();
  };

  const createAndAdd = () => {
    openModal({
      kind: "contact-form",
      contact: null,
      draft: contactDraftOf(typed),
      onSaved: (saved) =>
        addToGroup.mutate(
          { id: group.id, data: { contacts: [{ id: saved.id }] } },
          { onError: (error) => addErrorToast(errorToString(error as Error)) },
        ),
    });
    clearSearch();
  };

  const formatDate = (value: string) =>
    new Intl.DateTimeFormat(i18n.language, { dateStyle: "long" }).format(new Date(value));

  return (
    <article className="card group-card" aria-labelledby="group-card-name">
      <div className="card__menu">
        <DropdownMenu
          isOpen={menuOpen}
          onOpenChange={setMenuOpen}
          options={[
            {
              label: group.is_favorite
                ? t("contacts.favorites.remove")
                : t("contacts.favorites.add"),
              icon: group.is_favorite ? <StarSlash /> : <Star />,
              callback: () =>
                group.is_favorite
                  ? unfavorite.mutate({ id: group.id })
                  : favorite.mutate({ id: group.id }),
            },
            ...(group.is_writable
              ? [
                  {
                    label: t("contacts.groups.edit"),
                    icon: <Edit />,
                    callback: () => openModal({ kind: "group-form", group }),
                  },
                  {
                    label: t("contacts.groups.delete"),
                    icon: <Trash />,
                    variant: "danger" as const,
                    callback: () => openModal({ kind: "delete-group", group }),
                  },
                ]
              : []),
          ]}
        >
          <Button
            size="small"
            color="brand"
            variant="tertiary"
            icon={<More />}
            aria-label={t("contacts.groups.actions")}
            onClick={() => setMenuOpen(!menuOpen)}
            data-testid="group-actions-button"
          />
        </DropdownMenu>
      </div>

      <div className="group-card__header">
        <GroupIcon name={group.name} size="lg" brand />
        <div className="group-card__heading">
          <h2 id="group-card-name" className="group-card__name">
            {group.name}
          </h2>
          {group.description && <p className="group-card__description">{group.description}</p>}
          {!group.is_writable && (
            <p className="group-card__provenance">
              {group.source
                ? t("contacts.groups.syncedNote", { source: group.source })
                : t("contacts.groups.orgNote")}
            </p>
          )}
          {group.is_writable && group.is_org_group && (
            <p className="group-card__provenance">{t("contacts.groups.sharedNote")}</p>
          )}
        </div>
      </div>

      <div className="group-card__meta">
        <div>
          <p className="group-card__count">
            {t("contacts.groups.memberCount", { count: group.members_count })}
          </p>
          <p className="group-card__dates">
            {t("contacts.groups.dates", {
              created: formatDate(group.created_at),
              updated: formatDate(group.updated_at),
            })}
          </p>
        </div>
        {group.is_writable && (
          <Button
            size="small"
            color="brand"
            variant="secondary"
            icon={<Plus />}
            onClick={() => inputRef.current?.focus()}
            data-testid="group-add-member"
          >
            {t("contacts.groups.addMember")}
          </Button>
        )}
      </div>

      {/* The suggestions cover the members, so they close when the focus
          leaves. It counts for the search and its suggestions together, so
          that tabbing from the search to a suggestion keeps them shown. */}
      <div
        className="member-picker"
        onFocus={() => setSuggestionsOpen(true)}
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget)) setSuggestionsOpen(false);
        }}
        onKeyDown={(event) => {
          if (event.key === "Escape") setSuggestionsOpen(false);
        }}
      >
        <div className="member-search">
          <UserSearch size={20} aria-hidden="true" />
          <input
            ref={inputRef}
            type="search"
            className="member-search__input"
            placeholder={
              group.is_writable
                ? t("contacts.groups.searchOrAddMember")
                : t("contacts.groups.searchMember")
            }
            aria-label={t("contacts.groups.searchMember")}
            value={query}
            data-testid="group-member-search"
            onClick={() => setSuggestionsOpen(true)}
            onChange={(event) => {
              setSuggestionsOpen(true);
              setQuery(event.target.value);
              setPastedList(null);
            }}
            onPaste={(event) => {
              const text = event.clipboardData.getData("text");
              if (!group.is_writable || !isEmailList(text)) return;
              event.preventDefault();
              setQuery("");
              setPastedList(parseEmailList(text));
            }}
            onKeyDown={(event) => {
              // The server finds the contact, so there is no need to wait
              // for the search.
              if (event.key === "Enter" && !event.nativeEvent.isComposing && group.is_writable) {
                addTypedEmail();
              }
            }}
          />
        </div>

        {pastedList && (
          <PastedList group={group} members={members} list={pastedList} onClose={clearSearch} />
        )}

        {suggestionsOpen &&
          !pastedList &&
          (showMe || candidates.length > 0 || showNewEmail || showNewContact) && (
            <div
              className="member-candidates"
              aria-label={t("contacts.groups.addCandidates")}
              // Keep the focus in the search on a click. Safari gives none to
              // a button, so the box would close before the click lands.
              onMouseDown={(event) => event.preventDefault()}
            >
              <p className="member-candidates__title">
                {showNewContact
                  ? t("contacts.groups.noContactFound")
                  : t("contacts.groups.addCandidates")}
              </p>
              {showMe && me && (
                <button
                  type="button"
                  className="member-candidates__item"
                  disabled={addMe.isPending}
                  data-testid="group-add-me"
                  onClick={() => {
                    addMe.mutate(
                      { id: group.id },
                      { onError: (error) => addErrorToast(addMeErrorMessage(error, t)) },
                    );
                    clearSearch();
                  }}
                >
                  <ContactAvatar name={me.display_name} />
                  <span className="member-row__body">
                    <span className="member-row__name">
                      {t("contacts.groups.me", { name: me.display_name })}
                    </span>
                    {me.emails[0]?.value && (
                      <span className="member-row__email">{me.emails[0].value}</span>
                    )}
                  </span>
                  <Plus size={20} />
                </button>
              )}
              {candidates.map((contact) => (
                <button
                  key={contact.id}
                  type="button"
                  className="member-candidates__item"
                  data-testid={`group-add-${contact.id}`}
                  onClick={() => {
                    addToGroup.mutate({ id: group.id, data: { contacts: [{ id: contact.id }] } });
                    clearSearch();
                  }}
                >
                  <ContactAvatar
                    name={contact.display_name}
                    givenName={contact.given_name}
                    familyName={contact.family_name}
                    photo={contact.photo}
                  />
                  <span className="member-row__body">
                    <span className="member-row__name">{contact.display_name}</span>
                    {contact.emails?.[0]?.value && (
                      <span className="member-row__email">{contact.emails[0].value}</span>
                    )}
                  </span>
                  <Plus size={20} />
                </button>
              ))}
              {showNewEmail && (
                <button
                  type="button"
                  className="member-candidates__item"
                  disabled={isAddingEmail}
                  data-testid="group-add-email"
                  onClick={addTypedEmail}
                >
                  <ContactAvatar name={typed} />
                  <span className="member-row__body">
                    <span className="member-row__name">{typed}</span>
                  </span>
                  <Plus size={20} />
                </button>
              )}
              {showNewContact && (
                <button
                  type="button"
                  className="member-candidates__item"
                  data-testid="group-create-contact"
                  onClick={createAndAdd}
                >
                  <UserAdd size={32} />
                  <span className="member-row__body">
                    <span className="member-row__name">
                      {t("contacts.groups.createContact", { name: typed })}
                    </span>
                    <span className="member-row__email">
                      {t("contacts.groups.createContactHint")}
                    </span>
                  </span>
                </button>
              )}
            </div>
          )}
      </div>

      {isLoading ? (
        <div className="pane-empty">
          <Spinner />
        </div>
      ) : (
        <ul className="member-list">
          {visibleMembers.map((member) => (
            <li key={member.id} className="member-row">
              <Link
                to="/contacts/{-$contactId}"
                params={{ contactId: member.id }}
                className="member-row__link"
              >
                <ContactAvatar
                  name={member.display_name}
                  givenName={member.given_name}
                  familyName={member.family_name}
                  photo={member.photo}
                />
                <span className="member-row__body">
                  <span className="member-row__name">
                    {member.display_name}
                    {member.is_me && <span className="me-mark">{t("contacts.me.mark")}</span>}
                  </span>
                  {member.emails?.[0]?.value && (
                    <span className="member-row__email">{member.emails[0].value}</span>
                  )}
                </span>
              </Link>
              <MemberRole group={group} member={member} />
            </li>
          ))}
          {members.length === 0 && (
            <li className="member-list__empty">{t("contacts.groups.noMembers")}</li>
          )}
          {members.length > 0 && visibleMembers.length === 0 && (
            <li className="member-list__empty">{t("contacts.groups.noMemberMatch")}</li>
          )}
        </ul>
      )}
    </article>
  );
};

export const GroupDetail = ({ groupId }: { groupId?: string }) => {
  const { t } = useTranslation();
  const { groups, isLoading } = useGroups();
  const group = groups.find((candidate) => candidate.id === groupId);

  if (!groupId) {
    return (
      <div className="pane-empty pane-empty--detail" data-testid="group-detail-empty">
        <p>{t("contacts.groups.selectGroup")}</p>
      </div>
    );
  }

  return (
    <div className="detail" data-testid="group-detail">
      <div className="detail__toolbar">
        <Link
          to="/groups/{-$groupId}"
          params={{ groupId: undefined }}
          className="detail__back"
          aria-label={t("contacts.detail.back")}
        >
          <ArrowLeft />
        </Link>
      </div>
      {group ? (
        <GroupCard group={group} />
      ) : (
        <div className="pane-empty">
          {isLoading ? <Spinner /> : <p>{t("contacts.groups.notFound")}</p>}
        </div>
      )}
    </div>
  );
};
