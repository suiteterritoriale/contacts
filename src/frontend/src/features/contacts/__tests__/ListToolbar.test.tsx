import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import { ListToolbar } from "../components/contact-list/ContactList";
import { parseContactsSearch } from "../navigation";

vi.mock("@tanstack/react-router", () => ({ useNavigate: () => vi.fn(), Link: () => null }));
vi.mock("react-i18next", () => ({
  initReactI18next: { type: "3rdParty", init: () => {} },
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock("@gouvfr-lasuite/ui-components", () => ({
  Button: () => null,
  Spinner: () => null,
  DropdownMenu: ({ options }: { options: { label: string; isChecked?: boolean }[] }) => (
    <ul>
      {options.map((option) => (
        <li key={option.label} aria-checked={!!option.isChecked}>
          {option.label}
        </li>
      ))}
    </ul>
  ),
}));
vi.mock("../hooks/useContactsQueries", () => ({
  useLabels: () => ({ labels: [{ id: "l1", name: "Agent" }] }),
}));
vi.mock("../modals", () => ({ useContactsModals: () => ({ openModal: vi.fn() }) }));

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  container = document.createElement("div");
  root = createRoot(container);
});

afterEach(() => act(() => root.unmount()));

const checkedFor = (search: Record<string, unknown>) => {
  act(() => root.render(<ListToolbar search={parseContactsSearch(search)} />));
  return [...container.querySelectorAll('li[aria-checked="true"]')].map((li) => li.textContent);
};

describe("ListToolbar", () => {
  it("checks the filter that the URL holds", () => {
    expect(checkedFor({})).toEqual(["contacts.list.filterAll"]);
    expect(checkedFor({ favorites: "1" })).toEqual(["contacts.nav.favorites"]);
    expect(checkedFor({ label: "l1" })).toEqual(["Agent"]);
    expect(checkedFor({ book: "personal" })).toEqual(["contacts.list.bookPersonal"]);
    expect(checkedFor({ book: "organization" })).toEqual(["contacts.list.bookOrganization"]);
  });
});
