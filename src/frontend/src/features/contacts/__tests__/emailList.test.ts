import { describe, expect, it } from "vitest";
import { isEmailList, parseEmailList } from "../emailList";

describe("parseEmailList", () => {
  it.each(["a@x.fr, b@x.fr", "a@x.fr;b@x.fr;", "a@x.fr b@x.fr", "a@x.fr\r\n\r\nb@x.fr\r\n"])(
    "reads the addresses of %j",
    (text) => {
      expect(parseEmailList(text)).toEqual({
        people: [{ email: "a@x.fr" }, { email: "b@x.fr" }],
        duplicateCount: 0,
        unreadable: [],
      });
    },
  );

  it("reads the names", () => {
    const text = 'Claire Morel <claire@x.fr>, "Petit, Benoît" <b@x.fr>; Durand, Alice <a@x.fr>';
    expect(parseEmailList(text)).toEqual({
      people: [
        { email: "claire@x.fr", name: "Claire Morel" },
        { email: "b@x.fr", name: "Petit, Benoît" },
        { email: "a@x.fr", name: "Durand, Alice" },
      ],
      duplicateCount: 0,
      unreadable: [],
    });
  });

  it("reads the rows of a spreadsheet", () => {
    expect(parseEmailList("Claire\tMorel\tclaire@x.fr\nPaul\tPetit\tpaul@x.fr").people).toEqual([
      { email: "claire@x.fr", name: "Claire Morel" },
      { email: "paul@x.fr", name: "Paul Petit" },
    ]);
  });

  it("does not repeat an address as a name", () => {
    expect(parseEmailList("a@x.fr <a@x.fr>").people).toEqual([{ email: "a@x.fr" }]);
  });

  it("counts an address once, in any case", () => {
    const list = parseEmailList("a@x.fr, A@X.fr, b@x.fr");
    expect(list.people).toHaveLength(2);
    expect(list.duplicateCount).toBe(1);
  });

  it("gives what it cannot read", () => {
    const list = parseEmailList("jean.dupont@, Claire <c@x.fr>; hélène@x.fr\nPaul Petit\na@local");
    expect(list.people).toEqual([{ email: "c@x.fr", name: "Claire" }]);
    expect(list.unreadable).toEqual(["jean.dupont@", "hélène@x.fr", "Paul Petit", "a@local"]);
  });

  it("leaves out the punctuation around an address", () => {
    const list = parseEmailList("(a@x.fr). mailto:b@x.fr, o'brien@x.fr.");
    expect(list.people.map(({ email }) => email)).toEqual(["a@x.fr", "b@x.fr", "o'brien@x.fr"]);
    expect(list.unreadable).toEqual([]);
  });
});

describe("isEmailList", () => {
  it.each(["a@x.fr, b@x.fr", "Claire <c@x.fr>"])("takes %j", (text) => {
    expect(isEmailList(text)).toBe(true);
  });

  it.each(["", "Claire Morel", " a@x.fr\n", "jean.dupont@"])("leaves %j to the search", (text) => {
    expect(isEmailList(text)).toBe(false);
  });
});
