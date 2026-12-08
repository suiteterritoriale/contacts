/**
 * Collapsed help on CSV files. An export from another contacts app needs
 * nothing; a spreadsheet needs column names on its first row.
 */

import { useTranslation } from "react-i18next";

const SAMPLE_COLUMNS = ["firstName", "lastName", "email", "phone"];
const SAMPLE_ROWS = ["first", "second"];
const STEPS = ["header", "rows", "save"];

export const CsvHelp = () => {
  const { t } = useTranslation();
  const key = (name: string) => `contacts.import.csvHelp.${name}`;

  return (
    <details className="import-modal__help">
      <summary>{t(key("title"))}</summary>
      <div className="import-modal__help-body">
        <section>
          <h3>{t(key("exportTitle"))}</h3>
          <p>{t(key("exportText"))}</p>
        </section>

        <section>
          <h3>{t(key("sheetTitle"))}</h3>
          <ol>
            {STEPS.map((step) => (
              <li key={step}>{t(key(`steps.${step}`))}</li>
            ))}
          </ol>
          <div className="import-modal__sheet" aria-hidden="true">
            <table>
              <thead>
                <tr>
                  <th />
                  {SAMPLE_COLUMNS.map((column, index) => (
                    <th key={column}>{String.fromCharCode(65 + index)}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                <tr className="import-modal__sheet-header">
                  <th>1</th>
                  {SAMPLE_COLUMNS.map((column) => (
                    <td key={column}>{t(key(`header.${column}`))}</td>
                  ))}
                </tr>
                {SAMPLE_ROWS.map((row, index) => (
                  <tr key={row}>
                    <th>{index + 2}</th>
                    {SAMPLE_COLUMNS.map((column) => (
                      <td key={column}>{t(key(`sample.${row}.${column}`))}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section>
          <h3>{t(key("knownTitle"))}</h3>
          <p className="import-modal__known">
            {t(key("known"))
              .split(", ")
              .map((column) => (
                <code key={column}>{column}</code>
              ))}
          </p>
          <ul>
            <li>{t(key("nameRequired"))}</li>
            <li>{t(key("moreValues"))}</li>
            <li>{t(key("otherColumns"))}</li>
          </ul>
        </section>
      </div>
    </details>
  );
};
