import { useState } from "react";
import { latestDetails, stageStatuses, type Turn } from "../lib/conversation";
import { STAGES, type ProviderOption, type Source, type StageDetails, type StageStatus } from "../lib/types";
import { Markdown } from "./Markdown";
import { Icon, STATUS_LABELS, StatusDot } from "./primitives";

export const EXAMPLE_PROMPTS = [
  {
    title: "Revenue & Positioning",
    summary: "Analyse OpenAI's latest revenue figures against Anthropic.",
    prompt: "Analyse OpenAI's latest revenue figures and competitive positioning against Anthropic.",
  },
  {
    title: "Enterprise Adoption",
    summary: "Compare AI adoption rates in financial services across Q1–Q3.",
    prompt: "Compare enterprise AI adoption rates in financial services across Q1–Q3.",
  },
];

function formatTime(timestamp: number): string {
  return new Date(timestamp).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
}

export function EmptyState({ onUsePrompt }: { onUsePrompt: (prompt: string) => void }) {
  return (
    <section className="flex flex-1 flex-col items-center justify-center gap-gutter-md py-section text-center">
      <div className="pixel-shadow flex h-12 w-12 items-center justify-center rounded-sm border border-outline-variant bg-surface-container" aria-hidden="true">
        <Icon name="biotech" className="text-[24px] text-on-surface" />
      </div>
      <div className="flex max-w-md flex-col gap-gutter-xs">
        <h1 className="text-balance font-headline text-headline-lg text-on-surface">Enter a research query below to launch the pipeline.</h1>
        <p className="font-label text-label-sm text-on-surface-variant">Clarity → Research → Validation → Synthesis</p>
      </div>
      <div className="grid w-full max-w-xl grid-cols-1 gap-gutter-sm pt-gutter-sm sm:grid-cols-2">
        {EXAMPLE_PROMPTS.map((example) => (
          <button
            key={example.title}
            type="button"
            onClick={() => onUsePrompt(example.prompt)}
            className="flex flex-col gap-gutter-xs rounded-sm border border-outline-variant bg-surface-container-low p-gutter-md text-left transition-colors duration-state-change ease-state-change hover:border-primary hover:bg-surface-container"
          >
            <span className="flex items-center justify-between gap-gutter-sm">
              <span className="font-title text-title-md text-on-surface">{example.title}</span>
              <Icon name="north_east" className="text-[16px] text-on-surface-variant" />
            </span>
            <span className="font-body text-body-sm text-on-surface-variant">{example.summary}</span>
          </button>
        ))}
      </div>
    </section>
  );
}

export function UserMessage({ turn }: { turn: Turn }) {
  return (
    <article className="flex justify-end">
      <div className="pixel-shadow flex max-w-xl flex-col gap-gutter-xs rounded-sm border border-outline bg-surface-container-high p-gutter-md">
        <div className="flex items-center justify-between gap-gutter-md">
          <span className="font-label text-label-sm text-on-surface-variant">{turn.isClarificationAnswer ? "YOU · CLARIFICATION" : "YOU"}</span>
          <span className="font-label text-label-sm tabular-nums text-on-surface-variant">{formatTime(turn.submittedAt)}</span>
        </div>
        <p className="whitespace-pre-wrap text-pretty font-body text-body-md text-on-surface">{turn.query}</p>
      </div>
    </article>
  );
}

const CHIP_SUFFIX: Record<StageStatus, string> = { complete: "✓", active: "…", skipped: "SKIPPED", pending: "" };

function StageChips({ turn }: { turn: Turn }) {
  const statuses = stageStatuses(turn);
  return (
    <div className="flex flex-wrap items-center gap-gutter-xs">
      {STAGES.filter((stage) => statuses[stage.id] !== "pending").map((stage) => {
        const status = statuses[stage.id];
        const tone = status === "complete" ? "text-secondary" : status === "active" ? "text-tertiary" : "text-on-surface-variant";
        return (
          <span key={stage.id} className={`rounded-sm border border-outline-variant bg-surface-container-low px-gutter-sm py-gutter-xs font-label text-label-sm ${tone}`}>
            {stage.chip} {CHIP_SUFFIX[status]}
          </span>
        );
      })}
    </div>
  );
}

function describeDetails(details: StageDetails | null): string[] {
  if (!details) return [];
  const lines: string[] = [];
  if (details.clarity_status) lines.push(details.clarity_status === "clear" ? "Query is clear" : "Needs clarification");
  if (details.attempts !== undefined) lines.push(`Attempt #${details.attempts}`);
  if (details.confidence_score !== undefined) lines.push(`Confidence ${details.confidence_score}/10`);
  if (details.source_count !== undefined) lines.push(`${details.source_count} sources`);
  if (details.validation_result) lines.push(`Data ${details.validation_result}`);
  if (details.validator_feedback) lines.push(`Gap: ${details.validator_feedback}`);
  if (details.degraded_mode) lines.push(`Degraded: ${details.degraded_mode}`);
  return lines;
}

function StageTrace({ turn }: { turn: Turn }) {
  const statuses = stageStatuses(turn);
  return (
    <ol className="flex flex-col gap-gutter-sm" aria-live="polite">
      {STAGES.map((stage) => {
        const status = statuses[stage.id];
        const details = describeDetails(latestDetails(turn, stage.id));
        return (
          <li key={stage.id} className="flex items-start gap-gutter-sm">
            <StatusDot status={status} className="mt-1" />
            <div className="flex min-w-0 flex-col">
              <span className={`font-label text-label-sm ${status === "pending" ? "text-on-surface-variant" : "text-on-surface"}`}>
                {stage.title} · {STATUS_LABELS[status].toUpperCase()}
              </span>
              {details.length > 0 && <span className="font-body text-body-sm text-on-surface-variant">{details.join(" · ")}</span>}
              {status === "skipped" && <span className="font-body text-body-sm text-on-surface-variant">Confidence threshold met</span>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function SourcesList({ sources }: { sources: Source[] }) {
  return (
    <details className="group rounded-sm border border-outline-variant bg-surface-container-lowest">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-gutter-sm px-gutter-md py-gutter-sm font-label text-label-sm uppercase text-on-surface-variant hover:text-on-surface">
        <span>Research sources ({sources.length})</span>
        <Icon name="expand_more" className="text-[16px] transition-transform duration-surface-enter group-open:rotate-180" />
      </summary>
      <ol className="flex flex-col divide-y divide-outline-variant border-t border-outline-variant">
        {sources.map((source, index) => (
          <li key={`${source.url}-${index}`} className="flex flex-col gap-gutter-xs px-gutter-md py-gutter-sm">
            <span className="font-title text-body-sm text-on-surface">
              {index + 1}. {source.title}
            </span>
            {source.url && (
              <a href={source.url} target="_blank" rel="noopener noreferrer" className="break-all font-label text-label-sm text-secondary hover:underline">
                {source.url}
              </a>
            )}
            {source.snippet && <p className="font-body text-body-sm text-on-surface-variant">{source.snippet}</p>}
          </li>
        ))}
      </ol>
    </details>
  );
}

function CopyButton({ text }: { text: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      setState("failed"); // clipboard blocked (permissions or insecure context)
    }
    setTimeout(() => setState("idle"), 1400);
  };
  return (
    <button
      type="button"
      onClick={copy}
      className="inline-flex items-center gap-gutter-xs rounded-sm border border-outline-variant bg-surface-container-high px-gutter-sm py-gutter-xs text-on-surface transition-colors duration-state-change ease-state-change hover:border-primary"
    >
      <Icon name={state === "copied" ? "check" : "content_copy"} className="text-[14px]" />
      <span className="font-label text-label-sm" aria-live="polite">
        {state === "copied" ? "Copied" : state === "failed" ? "Copy blocked" : "Copy Brief"}
      </span>
    </button>
  );
}

interface AssistantTurnProps {
  turn: Turn;
  providers: ProviderOption[];
}

function CardHeader({ dotClass, title, turn }: { dotClass: string; title: string; turn: Turn }) {
  return (
    <header className="flex flex-wrap items-center justify-between gap-gutter-sm border-b border-outline-variant pb-gutter-sm">
      <div className="flex items-center gap-gutter-sm">
        <span className={`inline-block h-2 w-2 ${dotClass}`} aria-hidden="true" />
        <span className="font-label text-label-md text-on-surface">{title}</span>
      </div>
      <StageChips turn={turn} />
    </header>
  );
}

const CARD = "flex w-full flex-col gap-gutter-md rounded-sm border p-gutter-lg";

export function AssistantTurn({ turn, providers }: AssistantTurnProps) {
  if (turn.status === "running") {
    return (
      <article className={`${CARD} border-outline-variant bg-surface-container`} aria-busy="true">
        <CardHeader dotClass="bg-tertiary pixel-blink" title="RUNNING PIPELINE" turn={turn} />
        <StageTrace turn={turn} />
      </article>
    );
  }

  if (turn.status === "failed" || !turn.result) {
    return (
      <article className={`${CARD} border-error bg-error-container/40`} role="alert">
        <CardHeader dotClass="bg-error" title="RUN FAILED" turn={turn} />
        <p className="font-body text-body-md text-on-surface">{turn.error ?? "The research run did not finish."}</p>
      </article>
    );
  }

  const { result } = turn;
  if (result.kind === "clarification") {
    return (
      <article className={`${CARD} border-tertiary bg-surface-container`}>
        <CardHeader dotClass="bg-tertiary" title="CLARIFICATION NEEDED" turn={turn} />
        <p className="text-pretty font-body text-body-lg text-on-surface">{result.message}</p>
        <p className="font-label text-label-sm text-on-surface-variant">Answer below to continue this research thread.</p>
      </article>
    );
  }

  if (result.kind === "degraded") {
    return (
      <article className={`${CARD} border-error bg-surface-container`} role="alert">
        <CardHeader dotClass="bg-error" title="RESEARCH UNAVAILABLE" turn={turn} />
        <p className="font-body text-body-md text-on-surface">{result.message}</p>
        <p className="font-body text-body-sm text-on-surface-variant">The LLM provider rejected the request (quota or credentials). Try another provider or check its API key.</p>
      </article>
    );
  }

  const providerLabel = result.provider ? (providers.find((p) => p.id === result.provider)?.label ?? result.provider) : "MOCK DATA";
  const meta = [
    `${result.sources.length} SOURCE${result.sources.length === 1 ? "" : "S"}`,
    result.confidence_score !== null ? `CONFIDENCE ${result.confidence_score}/10` : null,
    `${(result.elapsed_ms / 1000).toFixed(1)}s`,
    providerLabel.toUpperCase(),
  ].filter(Boolean);

  return (
    <article className={`${CARD} border-outline-variant bg-surface-container`}>
      <CardHeader dotClass="bg-secondary" title="RESEARCHFLOW SYNTHESIS" turn={turn} />
      {result.used_mock && (
        <p role="note" className="flex items-start gap-gutter-sm rounded-sm border border-tertiary px-gutter-md py-gutter-sm font-body text-body-sm text-on-surface">
          <Icon name="warning" className="mt-0.5 text-[16px] text-tertiary" />
          <span>
            {result.provider
              ? "Part of this report uses offline fallback data: a live model or web search call failed or is not configured. Verify figures before relying on them."
              : "Offline demo: this report is built from mock data, not live research."}
          </span>
        </p>
      )}
      <Markdown text={result.message} />
      {result.sources.length > 0 && <SourcesList sources={result.sources} />}
      <footer className="flex flex-wrap items-center justify-between gap-gutter-sm border-t border-outline-variant pt-gutter-sm">
        <span className="font-label text-label-sm tabular-nums text-on-surface-variant">{meta.join(" · ")}</span>
        <CopyButton text={result.message} />
      </footer>
    </article>
  );
}
