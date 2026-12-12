import { MessageSquare, Plus, Search, Trash2, X } from "lucide-react";
import "./conversationHistory.css";
import { useId, useRef, useState } from "react";

import { Button } from "../../design/primitives";
import { LoadingStatus } from "../../shared/Activity";
import { ErrorState } from "../../shared/states";
import { COPY } from "./copy";
import { useSessions } from "./research";

const updatedAt = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
});

export function ConversationHistory({
  id,
  expanded,
  busy,
  currentId,
  onOpen,
  onClear,
}: {
  id: string;
  expanded: boolean;
  busy: boolean;
  currentId: string | null;
  onOpen: (id: string | null) => void;
  onClear: () => void;
}) {
  const [search, setSearch] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);
  const historyId = useId();
  const query = search.trim();
  const sessions = useSessions(query);

  return (
    <aside
      id={id}
      className="q-research-side"
      data-expanded={expanded}
      aria-labelledby={historyId}
    >
      <h2 id={historyId}>{COPY.history}</h2>
      <Button
        variant="primary"
        icon={Plus}
        disabled={busy}
        onClick={() => {
          onOpen(null);
        }}
      >
        {COPY.newSession}
      </Button>
      <div className="q-research-search">
        <Search size={16} aria-hidden="true" />
        <input
          ref={searchRef}
          className="q-input"
          type="search"
          maxLength={200}
          aria-label={COPY.searchHistory}
          placeholder={COPY.searchHistory}
          value={search}
          onChange={(event) => {
            setSearch(event.target.value);
          }}
        />
        {search && (
          <button
            type="button"
            className="q-icon-button q-press"
            aria-label={COPY.clearSearch}
            title={COPY.clearSearch}
            onClick={() => {
              setSearch("");
              searchRef.current?.focus();
            }}
          >
            <X size={14} aria-hidden="true" />
          </button>
        )}
      </div>
      <div className="q-research-history-results">
        {sessions.isLoading && (
          <LoadingStatus
            label={COPY.loadingHistory}
            className="q-research-history-status"
          />
        )}
        {sessions.isError && (
          <ErrorState
            error={sessions.error}
            retry={() => void sessions.refetch()}
          />
        )}
        {sessions.data?.length === 0 && (
          <p className="q-research-history-status" role="status">
            {query ? COPY.noMatches : COPY.noHistory}
          </p>
        )}
        {sessions.data && sessions.data.length > 0 && (
          <ul className="q-research-list">
            {sessions.data.map(({ id, title, updated }) => {
              const date = new Date(updated);
              const dateId = `${historyId}-${id}`;
              return (
                <li key={id}>
                  <button
                    type="button"
                    className="q-press q-research-item q-current-row"
                    aria-current={id === currentId ? "true" : undefined}
                    aria-label={title}
                    aria-describedby={dateId}
                    title={title}
                    disabled={busy}
                    onClick={() => {
                      onOpen(id);
                    }}
                  >
                    <MessageSquare
                      size={16}
                      strokeWidth={1.75}
                      aria-hidden="true"
                    />
                    <span className="q-research-item-details">
                      <span className="q-research-item-title">{title}</span>
                      <time id={dateId} dateTime={date.toISOString()}>
                        {updatedAt.format(date)}
                      </time>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
      <div className="q-research-history-footer">
        <Button
          variant="destructive"
          size="compact"
          icon={Trash2}
          disabled={busy || (query === "" && sessions.data?.length === 0)}
          onClick={onClear}
        >
          {COPY.clear}
        </Button>
      </div>
    </aside>
  );
}
