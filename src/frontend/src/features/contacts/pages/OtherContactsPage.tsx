/** The "Other contacts" page: the addresses the user collected in other apps. */

import { useTranslation } from "react-i18next";
import { Button, Spinner } from "@gouvfr-lasuite/ui-components";
import { Trash, UserAdd } from "@gouvfr-lasuite/ui-components/icons";
import { ContactAvatar } from "../components/avatar/ContactAvatar";
import { NextPageSentinel } from "../components/contact-list/NextPageSentinel";
import { useCorrespondents } from "../hooks/useContactsQueries";
import { useDeferredDeleteCorrespondent } from "../hooks/useDeferredDeleteCorrespondent";
import { useContactsModals } from "../modals";
import type { OtherContactsSearch } from "../navigation";

export const OtherContactsPage = ({ search }: { search: OtherContactsSearch }) => {
  const { t } = useTranslation();
  const { openModal } = useContactsModals();
  const list = useCorrespondents(search.q);
  const { hidden, remove } = useDeferredDeleteCorrespondent();
  const correspondents = list.correspondents.filter((other) => !hidden.has(other.id));
  const count = list.count - (list.correspondents.length - correspondents.length);
  const { isLoading } = list;

  return (
    <div className="contact-list other-contacts" data-testid="other-contacts">
      <header className="pane-header">
        <div className="pane-header__titles">
          <h1 className="pane-header__title">
            {search.q ? t("contacts.list.searchResults") : t("contacts.nav.otherContacts")}
          </h1>
          <span className="pane-header__subtitle">
            {isLoading ? " " : t("contacts.list.count", { count })}
          </span>
        </div>
      </header>

      <p className="contact-list__notice">{t("contacts.otherContacts.notice")}</p>

      {isLoading ? (
        <div className="pane-empty">
          <Spinner />
        </div>
      ) : correspondents.length === 0 ? (
        <div className="pane-empty">
          <p>{search.q ? t("contacts.list.noResults") : t("contacts.otherContacts.empty")}</p>
        </div>
      ) : (
        <div className="contact-list__sections">
          <div role="list">
            {correspondents.map((other) => {
              const name = other.name || other.email;
              return (
                <div key={other.id} role="listitem" className="contact-row">
                  <span className="contact-row__link">
                    <ContactAvatar name={name} />
                    <span className="contact-row__name">{name}</span>
                    {other.name && <span className="contact-row__email">{other.email}</span>}
                  </span>
                  <span className="contact-row__actions">
                    <Button
                      size="small"
                      color="neutral"
                      variant="tertiary"
                      aria-label={t("contacts.otherContacts.addNamed", { name })}
                      title={t("contacts.otherContacts.add")}
                      icon={<UserAdd />}
                      data-testid={`add-other-${other.id}`}
                      onClick={() =>
                        openModal({
                          kind: "contact-form",
                          contact: null,
                          promote: other,
                        })
                      }
                    />
                    <Button
                      size="small"
                      color="error"
                      variant="tertiary"
                      aria-label={t("contacts.otherContacts.deleteNamed", { name })}
                      title={t("contacts.otherContacts.delete")}
                      icon={<Trash />}
                      data-testid={`delete-other-${other.id}`}
                      onClick={() => remove(other)}
                    />
                  </span>
                </div>
              );
            })}
          </div>
          <NextPageSentinel {...list} />
        </div>
      )}
    </div>
  );
};
