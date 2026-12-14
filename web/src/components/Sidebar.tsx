import { STAGES, type ProviderOption, type StageId, type StageStatus } from "../lib/types";
import { Icon, PixelEmblem, STATUS_LABELS, StatusDot } from "./primitives";

interface SidebarProps {
  providers: ProviderOption[] | null;
  selectedProvider: string | null;
  onSelectProvider: (id: string) => void;
  threadId: string | null;
  onNewSession: () => void;
  stageStatuses: Record<StageId, StageStatus> | null;
  disabled: boolean;
}

function ProviderPicker({ providers, selectedProvider, onSelectProvider, disabled }: Pick<SidebarProps, "providers" | "selectedProvider" | "onSelectProvider" | "disabled">) {
  if (providers === null) {
    return <p className="font-label text-label-sm text-on-surface-variant">Loading providers…</p>;
  }
  if (providers.length === 0) {
    return (
      <span role="status" className="inline-flex items-center gap-gutter-xs self-start rounded-sm border border-tertiary px-gutter-sm py-gutter-xs text-tertiary">
        <span className="inline-block h-1.5 w-1.5 bg-tertiary" aria-hidden="true" />
        <span className="font-label text-label-sm">Offline demo · mock data</span>
      </span>
    );
  }
  const active = providers.find((p) => p.id === selectedProvider);
  return (
    <>
      <div className="flex flex-col gap-gutter-xs" role="radiogroup" aria-labelledby="provider-heading">
        {providers.map((provider) => {
          const selected = provider.id === selectedProvider;
          return (
            <button
              key={provider.id}
              type="button"
              role="radio"
              aria-checked={selected}
              disabled={disabled}
              onClick={() => onSelectProvider(provider.id)}
              className={`flex w-full items-center gap-gutter-sm rounded-sm border px-gutter-sm py-gutter-sm text-left transition-colors duration-state-change ease-state-change disabled:cursor-not-allowed disabled:opacity-60 ${
                selected ? "border-primary bg-surface-container-high" : "border-outline-variant bg-surface-container hover:bg-surface-container-high"
              }`}
            >
              <span className={`inline-block h-2.5 w-2.5 shrink-0 border ${selected ? "border-secondary bg-secondary" : "border-outline"}`} aria-hidden="true" />
              <Icon name={provider.id === "ollama" ? "desktop_windows" : "cloud"} className={`text-[16px] ${selected ? "text-on-surface" : "text-on-surface-variant"}`} />
              <span className="font-body text-body-sm text-on-surface">{provider.label}</span>
            </button>
          );
        })}
      </div>
      {active && (
        <span role="status" className="inline-flex items-center gap-gutter-xs self-start rounded-sm border border-secondary bg-secondary-container px-gutter-sm py-gutter-xs text-on-secondary-container">
          <span className="inline-block h-1.5 w-1.5 bg-secondary" aria-hidden="true" />
          <span className="font-label text-label-sm">{active.label} active</span>
        </span>
      )}
    </>
  );
}

export function Sidebar(props: SidebarProps) {
  const { threadId, onNewSession, stageStatuses } = props;
  return (
    <aside className="flex h-full flex-col justify-between gap-gutter-lg overflow-y-auto border-outline-variant bg-surface-container-low p-gutter-lg lg:border-r">
      <div className="flex flex-col gap-gutter-lg">
        <header className="flex items-start gap-gutter-sm border-b border-outline-variant pb-gutter-md">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-sm border border-outline-variant bg-surface-container-high" aria-hidden="true">
            <PixelEmblem />
          </div>
          <div className="flex min-w-0 flex-col gap-gutter-xs">
            <span className="font-headline text-title-md text-on-surface">ResearchFlow AI</span>
            <span className="font-body text-body-sm text-on-surface-variant">Multi-Agent Business Intelligence</span>
          </div>
        </header>

        <section className="flex flex-col gap-gutter-sm" aria-labelledby="provider-heading">
          <h2 id="provider-heading" className="font-label text-label-md uppercase text-on-surface-variant">LLM Provider</h2>
          <ProviderPicker {...props} />
        </section>

        <section className="flex flex-col gap-gutter-sm border-t border-outline-variant pt-gutter-md" aria-labelledby="session-heading">
          <h2 id="session-heading" className="font-label text-label-md uppercase text-on-surface-variant">Session</h2>
          <div className="flex items-center justify-between gap-gutter-sm rounded-sm border border-outline-variant bg-surface-container-lowest px-gutter-sm py-gutter-xs">
            <span className="font-label text-label-sm text-on-surface-variant">Thread</span>
            <span className="font-label text-label-sm tabular-nums text-on-surface" title={threadId ?? undefined}>
              {threadId ? threadId.slice(0, 12) : "—"}
            </span>
          </div>
          <button
            type="button"
            onClick={onNewSession}
            className="inline-flex w-full items-center justify-center gap-gutter-sm rounded-sm border border-outline-variant bg-surface-container px-gutter-md py-gutter-sm text-on-surface transition-colors duration-state-change ease-state-change hover:bg-surface-container-high"
          >
            <Icon name="refresh" className="text-[16px]" />
            <span className="font-label text-label-md">New Session</span>
          </button>
        </section>

        <section className="flex flex-col gap-gutter-sm border-t border-outline-variant pt-gutter-md" aria-labelledby="pipeline-heading">
          <h2 id="pipeline-heading" className="font-label text-label-md uppercase text-on-surface-variant">Pipeline Stages</h2>
          <ol className="flex flex-col gap-gutter-sm">
            {STAGES.map((stage, index) => {
              const status = stageStatuses?.[stage.id] ?? "pending";
              return (
                <li key={stage.id} className="flex items-start gap-gutter-sm">
                  <StatusDot status={stageStatuses ? status : "complete"} className="mt-1" />
                  <div className="flex flex-col">
                    <span className="font-label text-label-sm text-on-surface">
                      {String(index + 1).padStart(2, "0")} · {stage.title}
                      {stageStatuses && <span className="sr-only"> — {STATUS_LABELS[status]}</span>}
                    </span>
                    <span className="font-body text-body-sm text-on-surface-variant">{stage.description}</span>
                  </div>
                </li>
              );
            })}
          </ol>
        </section>
      </div>

      <footer className="flex items-center justify-between gap-gutter-sm border-t border-outline-variant pt-gutter-md">
        <span className="font-label text-label-sm text-on-surface-variant">LANGGRAPH PIPELINE</span>
        <span className="font-label text-label-sm tabular-nums text-on-surface-variant">{STAGES.length} AGENTS</span>
      </footer>
    </aside>
  );
}
