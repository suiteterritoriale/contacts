/**
 * Collapsed help on the columns of a CSV file: an example, then the
 * columns grouped by subject.
 */

import { useTranslation } from "react-i18next";

const EXAMPLE_COLUMNS = ["firstName", "lastName", "email", "phone", "organization"];
const GROUPS = ["name", "work", "details", "other"];

export const CsvHelp = () => {
  const { t } = useTranslation();

  return (
    <details className="import-modal__help">
      <summary>{t("contacts.import.csvHelp.title")}</summary>
      <div className="import-modal__help-body">
        <p>{t("contacts.import.csvHelp.asIs")}</p>
        <p>{t("contacts.import.csvHelp.firstRow")}</p>
        <div className="import-modal__example">
          <table>
            <thead>
              <tr>
                {EXAMPLE_COLUMNS.map((column) => (
                  <th key={column}>{t(`contacts.import.csvHelp.header.${column}`)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              <tr>
                {EXAMPLE_COLUMNS.map((column) => (
                  <td key={column}>{t(`contacts.import.csvHelp.sample.${column}`)}</td>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
        <dl className="import-modal__columns">
          {GROUPS.map((group) => (
            <div key={group}>
              <dt>{t(`contacts.import.csvHelp.groups.${group}`)}</dt>
              <dd>
                {t(`contacts.import.csvHelp.columns.${group}`)
                  .split(", ")
                  .map((column) => (
                    <code key={column}>{column}</code>
                  ))}
              </dd>
            </div>
          ))}
        </dl>
        <ul>
          <li>{t("contacts.import.csvHelp.nameRequired")}</li>
          <li>{t("contacts.import.csvHelp.moreValues")}</li>
          <li>{t("contacts.import.csvHelp.otherColumns")}</li>
        </ul>
      </div>
    </details>
  );
};
