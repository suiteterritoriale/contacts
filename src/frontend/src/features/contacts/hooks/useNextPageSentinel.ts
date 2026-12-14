import { useEffect, useRef } from "react";

interface InfiniteList {
  hasNextPage: boolean;
  isFetchingNextPage: boolean;
  fetchNextPage: () => Promise<unknown>;
}

/**
 * A ref for an element at the end of an infinite list. When the element
 * comes into view, the next page loads. *rows* is the number of loaded rows:
 * a change makes the observer check the element again.
 */
export const useNextPageSentinel = (
  { hasNextPage, isFetchingNextPage, fetchNextPage }: InfiniteList,
  rows: number,
) => {
  const sentinelRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const sentinel = sentinelRef.current;
    if (!sentinel || !hasNextPage) return undefined;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting) && !isFetchingNextPage) {
        void fetchNextPage();
      }
    });
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [hasNextPage, isFetchingNextPage, fetchNextPage, rows]);
  return sentinelRef;
};
