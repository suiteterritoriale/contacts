import { describe, expect, it } from "vitest";
import type { TFunction } from "i18next";
import { colorOf, initialsOf } from "../components/avatar/ContactAvatar";
import { deleteModalPrefix } from "../components/contact-detail/DeleteContactModal";
import { filtersFromSearch, parseContactsSearch, replaceListFilter } from "../navigation";
import {
  addMeRow,
  contactDraftOf,
  honorificOf,
  composedNameOf,
  contactMatches,
  hasEmail,
  isEmail,
  sectionLetterOf,
  sortNameOf,
  splitAroundFamilyName,
  structuredNameOf,
  websiteHref,
} from "../utils";

describe("isEmail", () => {
  it("takes one complete address", () => {
    expect(isEmail(" claire@example.org ")).toBe(true);
    for (const text of ["claire", "claire@", "claire@example", "a@b.fr, c@d.fr", "Claire <a@b.fr>"])
      expect(isEmail(text)).toBe(false);
  });
});

describe("hasEmail", () => {
  it("compares the whole address, in any case", () => {
    const contact = { emails: [{ value: "Claire@example.org" }] };
    expect(hasEmail(contact, "claire@example.org")).toBe(true);
    expect(hasEmail(contact, "claire@example.or")).toBe(false);
    expect(hasEmail({}, "claire@example.org")).toBe(false);
  });
});

describe("contactDraftOf", () => {
  it("reads a phone number or a name", () => {
    expect(contactDraftOf("06 12 34 56 78")).toEqual({
      phones: [{ type: "work", value: "06 12 34 56 78" }],
    });
    expect(contactDraftOf(" Claire Morel ")).toEqual({ full_name: "Claire Morel" });
  });
});

describe("contactMatches", () => {
  const alban = {
    display_name: "Alban Siou",
    emails: [{ value: "alban.siou@brigny.example" }],
    phones: [{ value: "+33 6 39 98 63 09" }],
  };

  it("matches every word of the name or emails, accents folded", () => {
    expect(contactMatches(alban, "siou alban")).toBe(true);
    expect(contactMatches(alban, "brigny")).toBe(true);
    expect(contactMatches({ ...alban, display_name: "Élodie" }, "elodie")).toBe(true);
    expect(contactMatches(alban, "siou talot")).toBe(false);
  });

  it("matches a phone number however it is spaced, trunk 0 optional", () => {
    expect(contactMatches(alban, "39 98 63")).toBe(true);
    expect(contactMatches(alban, "06 39 98 63 09")).toBe(true);
    expect(contactMatches(alban, "+33639")).toBe(true);
    expect(contactMatches(alban, "07 39")).toBe(false);
  });
});

describe("name helpers", () => {
  const helene = {
    honorific_prefix: "Dr",
    given_name: "Hélène",
    middle_name: " Marie ",
    family_name: "de La Tour",
    honorific_suffix: "",
  };

  it("composes the parts like the server fills a blank full name", () => {
    expect(composedNameOf(helene)).toBe("Hélène Marie de La Tour");
    expect(structuredNameOf(helene)).toBe("Dr Hélène Marie de La Tour");
    expect(composedNameOf({})).toBe("");
  });

  it("files a contact under its family name, else its displayed name", () => {
    expect(sortNameOf({ family_name: "Siou", display_name: "Alban Siou" })).toBe("Siou");
    expect(sortNameOf({ family_name: "", display_name: "Médiathèque" })).toBe("Médiathèque");
    // The family name of an organization is its contact person.
    expect(sortNameOf({ kind: "org", family_name: "Durand", display_name: "Médiathèque" })).toBe(
      "Médiathèque",
    );
  });

  it("splits the displayed name around the family name", () => {
    expect(splitAroundFamilyName("Hélène de La Tour", "de La Tour")).toEqual([
      "Hélène ",
      "de La Tour",
      "",
    ]);
    expect(splitAroundFamilyName("Claire D. (annuaire)", "Dubois")).toBeNull();
    expect(splitAroundFamilyName("Médiathèque", "")).toBeNull();
  });
});

describe("parseContactsSearch", () => {
  it("keeps known non-empty values only", () => {
    expect(
      parseContactsSearch({
        q: "jean",
        label: "l1",
        favorites: "1",
        sort: "desc",
        book: "organization",
        other: "x",
      }),
    ).toEqual({ q: "jean", label: "l1", favorites: "1", sort: "desc", book: "organization" });
  });

  it("drops empty or unexpected values", () => {
    expect(
      parseContactsSearch({ q: "", favorites: "true", sort: "asc", label: 3, book: "all" }),
    ).toEqual({
      q: undefined,
      label: undefined,
      favorites: undefined,
      sort: undefined,
      book: undefined,
    });
  });
});

describe("filtersFromSearch", () => {
  it("maps URL flags to API filters", () => {
    expect(filtersFromSearch({ q: "a", favorites: "1", sort: "desc", book: "personal" })).toEqual({
      q: "a",
      label: undefined,
      favorites: true,
      book: "personal",
      sortDesc: true,
    });
    expect(filtersFromSearch({})).toEqual({
      q: undefined,
      label: undefined,
      favorites: false,
      sortDesc: false,
    });
  });
});

describe("replaceListFilter", () => {
  const from = { q: "jean", sort: "desc", label: "l1", favorites: "1", book: "personal" } as const;

  it("sets one filter and clears the others", () => {
    expect(replaceListFilter(from, { book: "organization" })).toMatchObject({
      label: undefined,
      favorites: undefined,
      book: "organization",
    });
    expect(replaceListFilter(from, { label: "l2" })).toMatchObject({
      label: "l2",
      favorites: undefined,
      book: undefined,
    });
  });

  it("clears every filter but keeps the search text and the sort", () => {
    expect(replaceListFilter(from)).toEqual({
      q: "jean",
      sort: "desc",
      label: undefined,
      favorites: undefined,
      book: undefined,
    });
  });
});

describe("sectionLetterOf", () => {
  it("files accented names under their base letter", () => {
    expect(sectionLetterOf("Élodie Garnier")).toBe("E");
    expect(sectionLetterOf("  inès")).toBe("I");
  });

  it("files names not starting with a letter under #", () => {
    expect(sectionLetterOf("(annuaire)")).toBe("#");
    expect(sectionLetterOf("42 rue")).toBe("#");
    expect(sectionLetterOf("")).toBe("#");
  });
});

describe("initialsOf", () => {
  it("prefers the first and last name when both are known", () => {
    expect(initialsOf("Hélène de La Tour", "Hélène", "de La Tour")).toBe("HD");
    expect(initialsOf("Claire D. (annuaire)", "Claire", "Dubois")).toBe("CD");
    expect(initialsOf("Madonna", "Madonna", "")).toBe("MA");
  });

  it("uses first and last word initials", () => {
    expect(initialsOf("Jeanne Martin")).toBe("JM");
    expect(initialsOf("Jeanne Marie Martin")).toBe("JM");
  });

  it("uses two letters for single-word names", () => {
    expect(initialsOf("Jeanne")).toBe("JE");
  });

  it("falls back to ? for empty names", () => {
    expect(initialsOf("  ")).toBe("?");
  });
});

describe("colorOf", () => {
  it("is deterministic", () => {
    expect(colorOf("Jeanne Martin")).toBe(colorOf("Jeanne Martin"));
  });

  it("returns a hex color", () => {
    expect(colorOf("Anyone")).toMatch(/^#[0-9A-Fa-f]{6}$/);
  });
});

describe("honorificOf", () => {
  // A t() stub that echoes the key, so we assert the key lookup itself.
  const t = ((key: string) => key) as TFunction;

  it("maps forms of address to the translated honorific keys", () => {
    expect(honorificOf(t, { form_of_address: "mr" })).toBe("contacts.form.honorifics.mr");
    expect(honorificOf(t, { form_of_address: "ms" })).toBe("contacts.form.honorifics.ms");
    expect(honorificOf(t, { kind: "org", form_of_address: "ms" })).toBe("");
    expect(honorificOf(t, { form_of_address: "" })).toBe("");
    expect(honorificOf(t, {})).toBe("");
  });
});

describe("websiteHref", () => {
  it("prepends https:// to scheme-less values", () => {
    expect(websiteHref("example.com")).toBe("https://example.com");
    expect(websiteHref("example.com/a?b=c")).toBe("https://example.com/a?b=c");
  });

  it("keeps values that already have a scheme", () => {
    expect(websiteHref("https://example.com")).toBe("https://example.com");
    expect(websiteHref("http://example.com")).toBe("http://example.com");
  });
});

describe("deleteModalPrefix", () => {
  it("uses the permanent wording in the trash", () => {
    expect(deleteModalPrefix({ overlay_of: null }, true)).toBe("contacts.deleteForeverModal");
    expect(deleteModalPrefix({ overlay_of: "abc" }, true)).toBe("contacts.deleteForeverModal");
  });

  it("uses the revert wording for overlays and trash wording otherwise", () => {
    expect(deleteModalPrefix({ overlay_of: "abc" })).toBe("contacts.revertModal");
    expect(deleteModalPrefix({ overlay_of: null })).toBe("contacts.deleteModal");
  });
});

describe("addMeRow", () => {
  const card = { id: "c1", display_name: "Camille Martin", emails: [{ value: "c@example.org" }] };
  const account = { email: "me@example.org", full_name: "Me" };

  it("shows the card of the server", () => {
    expect(addMeRow(card, {}, account, new Set())).toEqual({
      display_name: "Camille Martin",
      emails: [{ value: "c@example.org" }],
    });
  });

  it("shows no row to a member", () => {
    expect(addMeRow(card, {}, account, new Set(["c1"]))).toBeNull();
  });

  it("shows the account in a personal group without a card", () => {
    expect(addMeRow(null, { is_org_group: false }, account, new Set())).toEqual({
      display_name: "Me",
      emails: [{ value: "me@example.org" }],
    });
  });

  it("shows no row in a shared group without a card", () => {
    expect(addMeRow(null, { is_org_group: true }, account, new Set())).toBeNull();
  });

  it("shows no row without a card and an account email", () => {
    expect(addMeRow(null, {}, { full_name: "Me" }, new Set())).toBeNull();
  });
});
