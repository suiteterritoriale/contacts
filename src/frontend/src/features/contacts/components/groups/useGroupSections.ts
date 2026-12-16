import { useTranslation } from "react-i18next";

import type { ContactGroup } from "@/features/api/gen/models";

/** Splits groups into the user's own and the organization's. Empty sections are left out. */
export const useGroupSections = (groups: ContactGroup[]) => {
  const { t } = useTranslation();
  return [
    { title: t("contacts.groups.personal"), items: groups.filter((group) => !group.is_org_group) },
    {
      title: t("contacts.groups.organization"),
      items: groups.filter((group) => group.is_org_group),
    },
  ].filter((section) => section.items.length > 0);
};
