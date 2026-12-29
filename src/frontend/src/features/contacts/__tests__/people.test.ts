import { describe, expect, it } from "vitest";
import { newPeople, personOfContact, personOfEmail, personOfName } from "../people";

const contact = (id: string, ...emails: string[]) => ({
  id,
  display_name: id,
  emails: emails.map((value) => ({ value })),
});

describe("newPeople", () => {
  it("leaves out the members and the people already picked", () => {
    const result = newPeople(
      ["member@x.fr", "Picked@x.fr", "new@x.fr"].map((email) => personOfEmail({ email })),
      [personOfEmail({ email: "picked@x.fr" })],
      [contact("m", "Member@x.fr")],
    );
    expect(result.people.map(({ label }) => label)).toEqual(["new@x.fr"]);
    expect(result.memberCount).toBe(1);
    expect(result.pickedCount).toBe(1);
  });

  it("knows a contact by any of its addresses", () => {
    const picked = [personOfContact(contact("a", "a@x.fr", "a@home.fr"))];
    expect(newPeople([personOfEmail({ email: "a@home.fr" })], picked, []).pickedCount).toBe(1);
  });

  it("knows an address when its contact is picked next", () => {
    const picked = [personOfEmail({ email: "a@x.fr" })];
    expect(newPeople([personOfContact(contact("a", "a@x.fr"))], picked, []).pickedCount).toBe(1);
  });

  it("takes a name once, even when a member has it", () => {
    const roger = personOfName("Roger Hamilton");
    expect(newPeople([roger], [], [contact("Roger Hamilton")]).people).toEqual([roger]);
    expect(newPeople([personOfName("roger hamilton")], [roger], []).pickedCount).toBe(1);
  });

  it("takes two contacts that share an address", () => {
    const picked = [personOfContact(contact("a", "service@x.fr"))];
    const added = [personOfContact(contact("b", "service@x.fr"))];
    expect(newPeople(added, picked, []).people).toEqual(added);
  });
});
