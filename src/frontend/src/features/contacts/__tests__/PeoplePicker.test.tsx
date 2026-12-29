import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";

import { PeoplePicker } from "../components/groups/PeoplePicker";
import type { Person } from "../people";

const contacts = [
  { id: "c1", display_name: "Claire Morel", emails: [{ value: "claire@x.fr" }] },
  { id: "c2", display_name: "Julien Moreau", emails: [{ value: "julien@x.fr" }] },
];

vi.mock("../hooks/useContactsQueries", () => ({
  useContactsList: ({ q }: { q: string }) => ({
    contacts: contacts.filter(({ display_name }) => q && display_name.toLowerCase().includes(q)),
    isSuccess: true,
    isPlaceholderData: false,
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: { count?: number }) =>
      options?.count === undefined ? key : `${key}:${options.count}`,
  }),
}));

describe("PeoplePicker", () => {
  let container: HTMLDivElement;
  let root: Root;
  let picked: Person[];

  const Harness = ({ isOrgGroup }: { isOrgGroup: boolean }) => {
    const [people, setPeople] = useState<Person[]>([]);
    picked = people;
    return (
      <PeoplePicker
        people={people}
        onChange={setPeople}
        members={[]}
        me={null}
        isOrgGroup={isOrgGroup}
      />
    );
  };

  const input = () => container.querySelector("input")!;
  const labels = () => picked.map(({ label }) => label);
  const press = (key: string) => {
    const event = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true });
    act(() => void input().dispatchEvent(event));
  };
  const type = (value: string) =>
    act(() => {
      input().focus();
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(
        input(),
        value,
      );
      input().dispatchEvent(new Event("input", { bubbles: true }));
    });
  const search = (value: string) => {
    type(value);
    act(() => void vi.advanceTimersByTime(300));
  };
  const paste = (text: string) => {
    const event = new Event("paste", { bubbles: true, cancelable: true });
    Object.assign(event, { clipboardData: { getData: () => text } });
    act(() => void input().dispatchEvent(event));
    return event.defaultPrevented;
  };
  const render = (isOrgGroup = false) =>
    act(() => root.render(<Harness isOrgGroup={isOrgGroup} />));

  beforeEach(() => {
    vi.useFakeTimers();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    render();
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    vi.useRealTimers();
  });

  it("picks the highlighted contact", () => {
    search("more");
    press("ArrowDown");
    press("Enter");
    expect(picked.map(({ entry }) => entry)).toEqual([{ id: "c2" }]);
    expect(input().value).toBe("");
  });

  it("does not pick a result of an earlier search", () => {
    search("more");
    type("morel");
    press("Enter");
    expect(picked).toEqual([]);
  });

  it("picks a typed address at once, and the last one with Backspace goes", () => {
    type("new@x.fr");
    press("Enter");
    type("other@x.fr");
    press(",");
    expect(labels()).toEqual(["new@x.fr", "other@x.fr"]);
    press("Backspace");
    expect(labels()).toEqual(["new@x.fr"]);
  });

  it("picks a pasted list, and tells what it leaves out", () => {
    expect(paste("Zoé <zoe@x.fr>, b@x.fr; B@x.fr, broken@")).toBe(true);
    expect(labels()).toEqual(["Zoé", "b@x.fr"]);
    expect(container.textContent).toContain("duplicates:1");
    expect(container.textContent).toContain("unreadable:1");
  });

  it("leaves a pasted name to the search", () => {
    expect(paste("Claire Morel")).toBe(false);
  });

  it("keeps an address left in the field", () => {
    type("new@x.fr");
    act(() => input().blur());
    expect(labels()).toEqual(["new@x.fr"]);
  });

  it("offers to create a contact that nobody has", () => {
    search("Hugo Nouvel");
    press("Enter");
    expect(picked.map(({ entry }) => entry)).toEqual([{ name: "Hugo Nouvel" }]);
  });

  it("does not take a phone number for a name", () => {
    search("06 12 34 56 78");
    press("Enter");
    expect(picked).toEqual([]);
  });

  it("creates no contact for a shared group", () => {
    render(true);
    search("hugo");
    press("Enter");
    expect(picked).toEqual([]);
    expect(container.textContent).toContain("noContactFound");
  });
});
