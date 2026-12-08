/**
 * Upload a vCard (.vcf) or CSV file; the backend imports it asynchronously
 * and a summary shows when the task finishes.
 *
 * The window has three steps: choose a file, import, read the result.
 */

import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Alert,
  Button,
  Loader,
  Modal,
  ModalSize,
  Radio,
  RadioGroup,
  VariantType,
} from "@gouvfr-lasuite/ui-components";
import { errorToString } from "@/features/api/APIError";
import type { ScopeEnum } from "@/features/api/gen/models";
import { useAuth } from "@/features/auth/Auth";
import { useImportContacts } from "../../hooks/useContactsQueries";
import type { ImportTaskStatus } from "../../types";
import { CsvHelp } from "./CsvHelp";
import { FileDropZone } from "./FileDropZone";
import { ImportResult } from "./ImportResult";

interface ImportContactsModalProps {
  isOpen: boolean;
  onClose: () => void;
}

export const ImportContactsModal = ({ isOpen, onClose }: ImportContactsModalProps) => {
  const { t } = useTranslation();
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [result, setResult] = useState<ImportTaskStatus | null>(null);
  const [scope, setScope] = useState<ScopeEnum>("personal");
  const { user } = useAuth();
  const importContacts = useImportContacts();

  const chooseFile = (file: File | null) => {
    setSelectedFile(file);
    setResult(null);
    importContacts.reset();
  };

  const handleImport = async () => {
    if (!selectedFile) return;
    setResult(null);
    setResult(await importContacts.mutateAsync({ file: selectedFile, scope }));
  };

  const handleClose = () => {
    chooseFile(null);
    setScope("personal");
    onClose();
  };

  // A failed import has a result too, but its counts mean nothing.
  const summary = result?.status === "SUCCESS" ? result.result : undefined;
  const failureReason = result?.result?.error_details?.[0]?.reason;
  // The same file fails again for this reason: the user must fix it first.
  const mustChooseAnotherFile = failureReason === "no_known_column";

  const rightActions = summary ? (
    <>
      <Button color="neutral" variant="secondary" onClick={() => chooseFile(null)}>
        {t("contacts.import.importAnother")}
      </Button>
      <Button color="brand" onClick={handleClose}>
        {t("contacts.import.close")}
      </Button>
    </>
  ) : (
    <>
      <Button color="neutral" variant="secondary" onClick={handleClose}>
        {t("common.cancel")}
      </Button>
      <Button
        color="brand"
        onClick={() => void handleImport()}
        disabled={!selectedFile || importContacts.isPending || mustChooseAnotherFile}
        data-testid="import-confirm"
      >
        {t("contacts.import.import")}
      </Button>
    </>
  );

  return (
    <Modal
      isOpen={isOpen}
      onClose={handleClose}
      size={ModalSize.MEDIUM}
      title={t("contacts.import.title")}
      rightActions={rightActions}
    >
      <div className="import-modal">
        {importContacts.isPending && selectedFile ? (
          <div className="import-modal__progress" data-testid="import-progress">
            <Loader />
            <p>{t("contacts.import.inProgress", { file: selectedFile.name })}</p>
          </div>
        ) : summary ? (
          <ImportResult summary={summary} scope={scope} />
        ) : (
          <>
            <p>{t("contacts.import.description")}</p>
            <FileDropZone file={selectedFile} onChoose={chooseFile} />

            {importContacts.isError && (
              <Alert type={VariantType.ERROR}>{errorToString(importContacts.error as Error)}</Alert>
            )}
            {result?.status === "FAILURE" && (
              <Alert type={VariantType.ERROR} data-testid="import-failure">
                {failureReason === "no_known_column"
                  ? t("contacts.import.noKnownColumn")
                  : t("contacts.import.error")}
              </Alert>
            )}

            {user?.is_admin && (
              <RadioGroup className="import-modal__scope">
                <span className="import-modal__label">{t("contacts.import.where")}</span>
                <Radio
                  name="import-scope"
                  label={t("contacts.import.intoPersonal")}
                  checked={scope === "personal"}
                  onChange={() => setScope("personal")}
                />
                <Radio
                  name="import-scope"
                  label={t("contacts.import.intoOrganization")}
                  text={t("contacts.import.intoOrganizationHint")}
                  checked={scope === "organization"}
                  data-testid="import-into-organization"
                  onChange={() => setScope("organization")}
                />
              </RadioGroup>
            )}

            <CsvHelp />
          </>
        )}
      </div>
    </Modal>
  );
};
