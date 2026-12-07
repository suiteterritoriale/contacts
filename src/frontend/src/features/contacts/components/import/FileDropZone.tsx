import { useRef, useState, type DragEvent } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@gouvfr-lasuite/ui-components";
import { Upload } from "@gouvfr-lasuite/ui-components/icons";

const ACCEPTED_FILES = ".vcf,.vcard,.csv,text/vcard,text/csv";

interface FileDropZoneProps {
  file: File | null;
  onChoose: (file: File | null) => void;
}

/** A zone that takes a dropped file, or opens the file picker on a click. */
export const FileDropZone = ({ file, onChoose }: FileDropZoneProps) => {
  const { t } = useTranslation();
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragOver, setDragOver] = useState(false);

  const handleDrop = (event: DragEvent) => {
    event.preventDefault();
    setDragOver(false);
    onChoose(event.dataTransfer.files[0] ?? null);
  };

  const className = [
    "import-modal__drop",
    dragOver && "import-modal__drop--over",
    file && "import-modal__drop--chosen",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div
      className={className}
      onDragOver={(event) => {
        event.preventDefault();
        setDragOver(true);
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={handleDrop}
    >
      <input
        ref={inputRef}
        type="file"
        accept={ACCEPTED_FILES}
        data-testid="import-file-input"
        onChange={(event) => {
          onChoose(event.target.files?.[0] ?? null);
          // Lets the user choose the same file again, after a fix.
          event.target.value = "";
        }}
        hidden
      />
      {file ? (
        <>
          <span className="import-modal__filename">{file.name}</span>
          <Button
            color="neutral"
            variant="tertiary"
            size="small"
            onClick={() => inputRef.current?.click()}
          >
            {t("contacts.import.changeFile")}
          </Button>
        </>
      ) : (
        <>
          <span>{t("contacts.import.dropHere")}</span>
          <Button
            color="neutral"
            variant="secondary"
            icon={<Upload />}
            onClick={() => inputRef.current?.click()}
          >
            {t("contacts.import.selectFile")}
          </Button>
          <span className="import-modal__hint">{t("contacts.import.formats")}</span>
        </>
      )}
    </div>
  );
};
