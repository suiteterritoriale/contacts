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

type ListFilter = Pick<ContactsSearch, "label" | "favorites" | "book">;

/** Sets one filter and clears the others. The search text and the sort stay. */
export const replaceListFilter = (
  search: ContactsSearch,
  filter: ListFilter = {},
): ContactsSearch => ({
  ...search,
  label: undefined,
  favorites: undefined,
  book: undefined,
  ...filter,
});
