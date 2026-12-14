import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { Button, Spinner } from "@gouvfr-lasuite/ui-components";

interface NextPageSentinelProps {
  hasNextPage: boolean;
  isFetchingNextPage: boolean;
  isFetchNextPageError: boolean;
  fetchNextPage: () => Promise<unknown>;
}

/**
 * The end of an infinite list. When it comes into view, the next page loads.
 * After a failed load, it stops loading by itself and shows a retry button.
 */
export const NextPageSentinel = ({
  hasNextPage,
  isFetchingNextPage,
  isFetchNextPageError,
  fetchNextPage,
}: NextPageSentinelProps) => {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const failed = isFetchNextPageError && !isFetchingNextPage;

  useEffect(() => {
    const sentinel = ref.current;
    if (!sentinel || !hasNextPage || isFetchingNextPage || isFetchNextPageError) {
      return undefined;
    }
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) void fetchNextPage();
    });
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [hasNextPage, isFetchingNextPage, isFetchNextPageError, fetchNextPage]);

  return (
    <div ref={ref} className="contact-list__sentinel">
      {isFetchingNextPage && <Spinner size="sm" />}
      {failed && (
        <>
          <span>{t("contacts.list.loadMoreError")}</span>
          <Button
            size="small"
            color="neutral"
            variant="tertiary"
            onClick={() => void fetchNextPage()}
          >
            {t("contacts.list.retry")}
          </Button>
        </>
      )}
    </div>
  );
};
