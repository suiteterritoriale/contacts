import { useTranslation } from "react-i18next";
import { useConfig } from "@/features/config/ConfigProvider";

/** The largest file that the import accepts, as text in the language of the user (e.g. "10 MB"). */
export const useMaxImportSize = (): string => {
  const { i18n } = useTranslation();
  const { config } = useConfig();
  return new Intl.NumberFormat(i18n.language, {
    style: "unit",
    unit: "megabyte",
    maximumFractionDigits: 1,
  }).format(config.IMPORT_MAX_FILE_SIZE / 2 ** 20);
};
