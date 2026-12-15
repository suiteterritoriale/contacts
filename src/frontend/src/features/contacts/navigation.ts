/**
 * URL state of the contacts pages. The router keeps search values as raw
 * strings (see main.tsx), so flags are "1" rather than booleans.
 */

import type { ContactsListBook } from "@/features/api/gen/models";
import type { ContactFilters } from "./types";

export interface ContactsSearch {
  q?: string;
  label?: string;
  favorites?: "1";
  sort?: "desc";
  /** One address book only: the user's own, or the organization's. */
  book?: ContactsListBook;
}

const nonEmpty = (value: unknown) => (typeof value === "string" && value ? value : undefined);

export const parseContactsSearch = (search: Record<string, unknown>): ContactsSearch => ({
  q: nonEmpty(search.q),
  label: nonEmpty(search.label),
  favorites: search.favorites === "1" ? "1" : undefined,
  sort: search.sort === "desc" ? "desc" : undefined,
  book: search.book === "personal" || search.book === "organization" ? search.book : undefined,
});

export interface OtherContactsSearch {
  q?: string;
}

export const parseOtherContactsSearch = (search: Record<string, unknown>): OtherContactsSearch => ({
  q: nonEmpty(search.q),
});

export const filtersFromSearch = (search: ContactsSearch): ContactFilters => ({
  q: search.q,
  label: search.label,
  favorites: search.favorites === "1",
  book: search.book,
  sortDesc: search.sort === "desc",
});

/** One entry of the list's filter menu. */
export interface ListFilterChoice {
  kind: "all" | "favorites" | "label" | "book";
  /** The label id, or the address book. */
  value?: string;
  checked: boolean;
  /** The search values to set. Search text and sort stay as they are. */
  patch: Partial<ContactsSearch>;
}

const noFilter = { label: undefined, favorites: undefined, book: undefined };

/** The filter menu: one choice at a time, so each choice clears the others. */
export const listFilterChoices = (
  search: ContactsSearch,
  labelIds: string[],
): ListFilterChoice[] => [
  {
    kind: "all",
    checked: !(search.label || search.favorites || search.book),
    patch: noFilter,
  },
  { kind: "favorites", checked: !!search.favorites, patch: { ...noFilter, favorites: "1" } },
  ...labelIds.map((id) => ({
    kind: "label" as const,
    value: id,
    checked: search.label === id,
    patch: { ...noFilter, label: id },
  })),
  ...(["personal", "organization"] as const).map((book) => ({
    kind: "book" as const,
    value: book,
    checked: search.book === book,
    patch: { ...noFilter, book },
  })),
];
