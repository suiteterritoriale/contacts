/**
 * Collapsed help on CSV files. An export from another contacts app needs
 * nothing; for a spreadsheet, the user starts from a template.
 */

import { useTranslation } from "react-i18next";
import { Button } from "@gouvfr-lasuite/ui-components";
import { Download } from "@gouvfr-lasuite/ui-components/icons";
import { buildCsv, downloadCsv, type CsvSeparator } from "./csvTemplate";

const TEMPLATE_COLUMNS = [
  "formOfAddress",
  "firstName",
  "lastName",
  "organization",
  "department",
  "jobTitle",
  "email",
  "email2",
  "phone",
  "address",
  "website",
  "notes",
  "labels",
];
const TEMPLATE_ROWS = ["first", "second"];

export const CsvHelp = () => {
  const { t } = useTranslation();
  const key = (name: string) => `contacts.import.csvHelp.${name}`;

  const downloadTemplate = () => {
    const separator = t(key("template.separator")) as CsvSeparator;
    // Inside a cell, labels use the separator that is not the file's one.
    const labelSeparator = separator === ";" ? ", " : "; ";
    const cell = (row: string, column: string) => {
      const value = t(key(`template.rows.${row}.${column}`));
      return column === "labels" ? value.split(", ").join(labelSeparator) : value;
    };
    const rows = [
      TEMPLATE_COLUMNS.map((column) => t(key(`template.columns.${column}`))),
      ...TEMPLATE_ROWS.map((row) => TEMPLATE_COLUMNS.map((column) => cell(row, column))),
    ];
    downloadCsv(buildCsv(rows, separator), t(key("template.filename")));
  };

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
          <p>{t(key("sheetText"))}</p>
          <div>
            <Button
              color="neutral"
              variant="secondary"
              size="small"
              icon={<Download />}
              onClick={downloadTemplate}
            >
              {t(key("downloadTemplate"))}
            </Button>
          </div>
          <ul>
            <li>{t(key("removeExamples"))}</li>
            <li>{t(key("nameRequired"))}</li>
          </ul>
        </section>

        <section>
          <details className="import-modal__help">
            <summary>{t(key("knownTitle"))}</summary>
            <div className="import-modal__known-body">
              <p>{t(key("knownText"))}</p>
              <p className="import-modal__known">
                {t(key("known"))
                  .split(", ")
                  .map((column) => (
                    <code key={column}>{column}</code>
                  ))}
              </p>
              <p>{t(key("otherColumns"))}</p>
            </div>
          </details>
        </section>
      </div>
    </details>
  );
};
