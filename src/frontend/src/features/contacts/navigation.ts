/**
 * URL state of the contacts pages. The router keeps search values as raw
 * strings (see main.tsx), so flags are "1" rather than booleans.
 */

import type { ContactsListScope } from "@/features/api/gen/models";
import type { ContactFilters } from "./types";

export interface ContactsSearch {
  q?: string;
  label?: string;
  favorites?: "1";
  sort?: "desc";
  /** One address book only: the user's own, or the organization's. */
  scope?: ContactsListScope;
}

const nonEmpty = (value: unknown) => (typeof value === "string" && value ? value : undefined);

export const parseContactsSearch = (search: Record<string, unknown>): ContactsSearch => ({
  q: nonEmpty(search.q),
  label: nonEmpty(search.label),
  favorites: search.favorites === "1" ? "1" : undefined,
  sort: search.sort === "desc" ? "desc" : undefined,
  scope: search.scope === "personal" || search.scope === "organization" ? search.scope : undefined,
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
  scope: search.scope,
  sortDesc: search.sort === "desc",
});
