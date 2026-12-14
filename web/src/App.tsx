import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { AssistantTurn, EmptyState, UserMessage } from "./components/Chat";
import { Composer } from "./components/Composer";
import { Icon } from "./components/primitives";
import { Sidebar } from "./components/Sidebar";
import { ApiError, createSession, fetchProviders, streamResearch } from "./lib/api";
import { awaitingClarification, conversationReducer, initialConversation, isRunning, stageStatuses } from "./lib/conversation";
import type { ProviderOption } from "./lib/types";

const UNREACHABLE_MESSAGE = "Cannot reach the research service. Check your connection and reload the page.";
const STREAM_CLOSED_MESSAGE = "The connection closed before the research finished. Please try again.";

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

export default function App() {
  const [conversation, dispatch] = useReducer(conversationReducer, initialConversation);
  const [providers, setProviders] = useState<ProviderOption[] | null>(null);
  const [selectedProvider, setSelectedProvider] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [bootError, setBootError] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const runAbort = useRef<AbortController | null>(null);
  const streamEnd = useRef<HTMLDivElement>(null);

  const running = isRunning(conversation);
  const clarifying = awaitingClarification(conversation);
  const lastTurn = conversation.turns[conversation.turns.length - 1];

  const startSession = useCallback(async () => {
    runAbort.current?.abort();
    try {
      dispatch({ type: "session_started", threadId: await createSession() });
      setBootError(null);
    } catch (error) {
      setBootError(errorMessage(error, UNREACHABLE_MESSAGE));
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchProviders()
      .then((response) => {
        if (cancelled) return;
        setProviders(response.providers);
        setSelectedProvider(response.default);
      })
      .catch((error: unknown) => {
        if (!cancelled) setBootError(errorMessage(error, UNREACHABLE_MESSAGE));
      });
    void startSession();
    return () => {
      cancelled = true;
      runAbort.current?.abort();
    };
  }, [startSession]);

  useEffect(() => {
    streamEnd.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [conversation.turns]);

  const submit = async () => {
    const query = draft.trim();
    const threadId = conversation.threadId;
    if (!query || !threadId || running) return;

    const turnId = crypto.randomUUID();
    const controller = new AbortController();
    runAbort.current = controller;
    dispatch({ type: "turn_submitted", turnId, query, submittedAt: Date.now() });
    setDraft("");

    let settled = false;
    try {
      await streamResearch(
        { thread_id: threadId, query, provider: selectedProvider },
        (event) => {
          if (event.type === "result" || event.type === "error") settled = true;
          dispatch({ type: "event", turnId, event });
        },
        controller.signal,
      );
      if (!settled) dispatch({ type: "turn_failed", turnId, message: STREAM_CLOSED_MESSAGE });
    } catch (error) {
      if (controller.signal.aborted) return; // superseded by New Session
      dispatch({ type: "turn_failed", turnId, message: errorMessage(error, STREAM_CLOSED_MESSAGE) });
    } finally {
      if (runAbort.current === controller) runAbort.current = null;
    }
  };

  const applyExamplePrompt = (prompt: string) => {
    setDraft(prompt);
    document.getElementById("research-query")?.focus();
  };

  const sidebar = (
    <Sidebar
      providers={providers}
      selectedProvider={selectedProvider}
      onSelectProvider={setSelectedProvider}
      threadId={conversation.threadId}
      onNewSession={() => {
        setSidebarOpen(false);
        void startSession();
      }}
      stageStatuses={lastTurn ? stageStatuses(lastTurn) : null}
      disabled={running}
    />
  );

  return (
    <div className="grid h-dvh w-full grid-cols-1 lg:grid-cols-[280px_1fr]">
      <div className="hidden min-h-0 lg:block">{sidebar}</div>

      {sidebarOpen && (
        <div className="fixed inset-0 z-20 lg:hidden" role="dialog" aria-modal="true" aria-label="Settings">
          <button type="button" className="absolute inset-0 bg-background/70" aria-label="Close settings" onClick={() => setSidebarOpen(false)} />
          <div className="relative h-full w-[280px] max-w-[85vw]">{sidebar}</div>
        </div>
      )}

      <main className="bg-pixel-grid flex min-h-0 flex-col bg-background">
        <header className="flex w-full items-center justify-between gap-gutter-md border-b border-outline-variant bg-surface-container-lowest px-gutter-lg py-gutter-sm">
          <div className="flex items-center gap-gutter-sm">
            <button type="button" className="text-on-surface lg:hidden" aria-label="Open settings" onClick={() => setSidebarOpen(true)}>
              <Icon name="menu" className="text-[20px]" />
            </button>
            <span className="font-label text-label-md text-on-surface">RESEARCHFLOW AI</span>
            <span className="hidden font-label text-label-sm text-on-surface-variant sm:inline">·</span>
            <span className="hidden font-label text-label-sm text-on-surface-variant sm:inline">Clarity → Research → Validation → Synthesis</span>
          </div>
          <span className={`font-label text-label-sm tabular-nums ${running ? "text-tertiary" : "text-on-surface-variant"}`} role="status">
            {running ? "RUNNING" : clarifying ? "AWAITING CLARIFICATION" : "IDLE"}
          </span>
        </header>

        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto flex min-h-full w-full max-w-3xl flex-col gap-gutter-lg px-gutter-lg py-gutter-xl">
            {bootError && (
              <p role="alert" className="rounded-sm border border-error bg-error-container/40 p-gutter-md font-body text-body-md text-on-surface">
                {bootError}
              </p>
            )}
            {conversation.turns.length === 0 ? (
              <EmptyState onUsePrompt={applyExamplePrompt} />
            ) : (
              conversation.turns.map((turn) => (
                <div key={turn.id} className="flex flex-col gap-gutter-lg">
                  <UserMessage turn={turn} />
                  <AssistantTurn turn={turn} providers={providers ?? []} />
                </div>
              ))
            )}
            <div ref={streamEnd} />
          </div>
        </div>

        <div className="mx-auto w-full max-w-3xl px-gutter-lg pb-gutter-lg pt-gutter-sm">
          <Composer value={draft} onChange={setDraft} onSubmit={submit} clarifying={clarifying} busy={running} disabled={!conversation.threadId} />
        </div>
      </main>
    </div>
  );
}
