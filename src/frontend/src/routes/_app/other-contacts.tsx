import { createFileRoute } from "@tanstack/react-router";
import { parseOtherContactsSearch } from "@/features/contacts/navigation";
import { OtherContactsPage } from "@/features/contacts/pages/OtherContactsPage";

const OtherContactsRoute = () => {
  const search = Route.useSearch();
  return <OtherContactsPage search={search} />;
};

export const Route = createFileRoute("/_app/other-contacts")({
  validateSearch: parseOtherContactsSearch,
  component: OtherContactsRoute,
});
