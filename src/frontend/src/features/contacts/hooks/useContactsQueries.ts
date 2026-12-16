/**
 * Thin adapters over the generated react-query client: they unwrap the
 * `{status, data}` envelopes, flatten infinite pages and centralize cache
 * invalidation.
 */

import { useMemo } from "react";
import { keepPreviousData, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  contactsImportCsvCreate,
  contactsImportVcfCreate,
  useContactsCreate,
  useContactsDestroy,
  useContactsFavoriteCreate,
  useContactsFavoriteDestroy,
  useContactsForkCreate,
  useContactsListInfinite,
  useContactsPartialUpdate,
  useContactsRestoreCreate,
  useContactsRetrieve,
  useContactsShareCreate,
} from "@/features/api/gen/contacts/contacts";
import {
  useGroupsAddContactCreate,
  useGroupsAddMeCreate,
  useGroupsAddMeRetrieve,
  useGroupsContactsList,
  useGroupsCreate,
  useGroupsDestroy,
  useGroupsFavoriteCreate,
  useGroupsFavoriteDestroy,
  useGroupsList,
  useGroupsPartialUpdate,
  useGroupsRemoveContactCreate,
} from "@/features/api/gen/groups/groups";
import { useUsersMeCardDestroy, useUsersMeCardUpdate } from "@/features/api/gen/users/users";
import {
  useLabelsCreate,
  useLabelsDestroy,
  useLabelsList,
  useLabelsPartialUpdate,
} from "@/features/api/gen/labels/labels";
import {
  useCorrespondentsListInfinite,
  useCorrespondentsPromoteCreate,
} from "@/features/api/gen/correspondents/correspondents";
import {
  useChannelsCreate,
  useChannelsDestroy,
  useChannelsList,
} from "@/features/api/gen/channels/channels";
import type {
  ContactsListParams,
  CorrespondentsListParams,
  ScopeEnum,
} from "@/features/api/gen/models";
import { pollImportTask } from "../api";
import type { ContactFilters } from "../types";

const PAGE_SIZE = 50;

/** The number of the page that the `next` URL of a list response names. */
const nextPage = (lastPage: { data: { next?: string | null } }) => {
  const next = lastPage.data.next;
  if (!next) return undefined;
  const page = new URL(next, window.location.origin).searchParams.get("page");
  return page ? Number(page) : undefined;
};

/**
 * The paging options of an infinite list. During a search, the list keeps
 * the previous rows until the new rows arrive. Thus it does not go blank
 * between keystrokes.
 */
const pagingOptions = (searching: boolean) => ({
  placeholderData: searching ? keepPreviousData : undefined,
  initialPageParam: 1,
  getNextPageParam: nextPage,
});

/** The rows of the loaded pages, and the total count of the list. */
const usePagedRows = <T>(pages: { data: { results: T[]; count: number } }[] | undefined) => {
  const rows = useMemo(() => (pages ?? []).flatMap((page) => page.data.results), [pages]);
  return { rows, count: pages?.[0]?.data.count ?? rows.length };
};

const listParams = (filters: ContactFilters): ContactsListParams => {
  const params: ContactsListParams = { page_size: PAGE_SIZE };
  if (filters.q) params.q = filters.q;
  if (filters.label) params.label = filters.label;
  if (filters.group) params.group = filters.group;
  if (filters.favorites) params.favorites = true;
  if (filters.book) params.book = filters.book;
  if (filters.trash) params.trash = true;
  if (filters.sortDesc) params.sort = "desc";
  return params;
};

/** Infinite contact list for the given filters. */
export const useContactsList = (filters: ContactFilters, { enabled = true } = {}) => {
  const result = useContactsListInfinite(listParams(filters), {
    query: { enabled, ...pagingOptions(!!filters.q) },
  });
  const { rows: contacts, count } = usePagedRows(result.data?.pages);
  return { ...result, contacts, count };
};

export const useContact = (id: string | undefined) => {
  const query = useContactsRetrieve(id ?? "", { query: { enabled: !!id } });
  return { ...query, contact: query.data?.data ?? null };
};

export const useGroups = () => {
  const query = useGroupsList();
  return { ...query, groups: query.data?.data ?? [] };
};

export const useLabels = () => {
  const query = useLabelsList();
  return { ...query, labels: query.data?.data ?? [] };
};

export const useGroupContacts = (groupId: string | undefined) => {
  const query = useGroupsContactsList(groupId ?? "", {
    query: { enabled: !!groupId },
  });
  return { ...query, contacts: query.data?.data ?? [] };
};

/** The card that "add me" adds to the group, or null when the user has no card that fits. */
export const useAddMeCard = (groupId: string, enabled: boolean) => {
  const query = useGroupsAddMeRetrieve(groupId, { query: { enabled } });
  return { ...query, card: query.data?.data.contact ?? null };
};

/** Infinite list of the user's correspondents, by rank, that match *q*. */
export const useCorrespondents = (q?: string) => {
  const params: CorrespondentsListParams = { page_size: PAGE_SIZE };
  if (q) params.q = q;
  const result = useCorrespondentsListInfinite(params, {
    query: pagingOptions(!!q),
  });
  const { rows: correspondents, count } = usePagedRows(result.data?.pages);
  return { ...result, correspondents, count };
};

/** Orval keys plain queries as ["/api/v1.0/contacts/", …] but infinite ones
 *  as ["infinite", "/api/v1.0/contacts/", …]: match the URL anywhere. */
const INVALIDATE_PREFIXES = [
  "/api/v1.0/contacts/",
  "/api/v1.0/groups/",
  "/api/v1.0/labels/",
  "/api/v1.0/channels/",
  "/api/v1.0/correspondents/",
];

/** Return a function that invalidates all the address book queries. */
export const useInvalidate = () => {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({
      predicate: (query) =>
        query.queryKey.some(
          (part) =>
            typeof part === "string" &&
            INVALIDATE_PREFIXES.some((prefix) => part.startsWith(prefix)),
        ),
    });
  };
};

const withInvalidation = <T extends (options: { mutation: { onSuccess: () => void } }) => unknown>(
  useGeneratedMutation: T,
) =>
  function useMutationWithInvalidation() {
    const invalidate = useInvalidate();
    return useGeneratedMutation({ mutation: { onSuccess: invalidate } }) as ReturnType<T>;
  };

export const useCreateContact = withInvalidation(useContactsCreate);
export const useUpdateContact = withInvalidation(useContactsPartialUpdate);
export const useDeleteContact = withInvalidation(useContactsDestroy);
export const useRestoreContact = withInvalidation(useContactsRestoreCreate);
/** Create (or fetch) a personal, editable overlay of a read-only contact. */
export const useForkContact = withInvalidation(useContactsForkCreate);
/** Copy one of the user's contacts into the organization's address book. */
export const useShareContact = withInvalidation(useContactsShareCreate);
export const useFavoriteContact = withInvalidation(useContactsFavoriteCreate);
export const useUnfavoriteContact = withInvalidation(useContactsFavoriteDestroy);
/** Set or clear the user's own card. */
export const useSetMeCard = withInvalidation(useUsersMeCardUpdate);
export const useUnsetMeCard = withInvalidation(useUsersMeCardDestroy);

export const useCreateGroup = withInvalidation(useGroupsCreate);
export const useUpdateGroup = withInvalidation(useGroupsPartialUpdate);
export const useDeleteGroup = withInvalidation(useGroupsDestroy);
export const useAddContactToGroup = withInvalidation(useGroupsAddContactCreate);
/** Add the user's card to a group. Only a personal group can create a missing card. */
export const useAddMeToGroup = withInvalidation(useGroupsAddMeCreate);
export const useRemoveContactFromGroup = withInvalidation(useGroupsRemoveContactCreate);
export const useFavoriteGroup = withInvalidation(useGroupsFavoriteCreate);
export const useUnfavoriteGroup = withInvalidation(useGroupsFavoriteDestroy);

export const useCreateLabel = withInvalidation(useLabelsCreate);
export const useUpdateLabel = withInvalidation(useLabelsPartialUpdate);
export const useDeleteLabel = withInvalidation(useLabelsDestroy);

/**
 * Add a correspondent to the user's contacts, with its score. A failure
 * also refreshes the lists: the correspondent can be gone.
 */
export const usePromoteCorrespondent = () => {
  const invalidate = useInvalidate();
  return useCorrespondentsPromoteCreate({ mutation: { onSettled: invalidate } });
};

export const useCarddavChannels = () => {
  const query = useChannelsList();
  const channels = useMemo(
    () => (query.data?.data ?? []).filter((channel) => channel.type === "carddav"),
    [query.data],
  );
  return { ...query, channels };
};
export const useCreateChannel = withInvalidation(useChannelsCreate);
export const useDeleteChannel = withInvalidation(useChannelsDestroy);

/**
 * Upload a .vcf or .csv file and poll the import task to completion, into
 * the user's address book or (administrators) their organization's.
 */
export const useImportContacts = () => {
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: async ({ file, scope }: { file: File; scope: ScopeEnum }) => {
      const isCsv = /\.csv$/i.test(file.name) || file.type === "text/csv";
      const upload = isCsv ? contactsImportCsvCreate : contactsImportVcfCreate;
      const response = await upload({ file, scope });
      return pollImportTask(response.data.task_id);
    },
    onSuccess: invalidate,
    // The import window shows the error itself.
    meta: { noGlobalError: true },
  });
};
