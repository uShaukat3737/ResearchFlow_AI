import { useEffect, useRef, type FormEvent, type KeyboardEvent } from "react";
import { Icon } from "./primitives";

/** Must match MAX_QUERY_CHARS in app/server/api.py. */
export const MAX_QUERY_CHARS = 4000;
const COUNTER_THRESHOLD = MAX_QUERY_CHARS - 400;

interface ComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  clarifying: boolean;
  busy: boolean;
  disabled: boolean;
}

export function Composer({ value, onChange, onSubmit, clarifying, busy, disabled }: ComposerProps) {
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const canSubmit = !busy && !disabled && value.trim().length > 0;

  useEffect(() => {
    if (clarifying) inputRef.current?.focus();
  }, [clarifying]);

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    if (canSubmit) onSubmit();
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  };

  return (
    <form onSubmit={submit} className={`pixel-shadow flex flex-col gap-gutter-sm rounded-sm border bg-surface-container p-gutter-md ${clarifying ? "border-tertiary" : "border-outline-variant"}`}>
      <div className="flex items-center justify-between gap-gutter-sm">
        <label htmlFor="research-query" className={`font-label text-label-sm uppercase ${clarifying ? "text-tertiary" : "text-on-surface-variant"}`}>
          {clarifying ? "Your clarification" : "Research Query"}
        </label>
        <span className={`font-label text-label-sm text-on-surface-variant ${value.length >= COUNTER_THRESHOLD ? "" : "hidden sm:inline"}`}>
          {value.length >= COUNTER_THRESHOLD ? `${value.length}/${MAX_QUERY_CHARS}` : "ENTER TO RUN · SHIFT+ENTER NEW LINE"}
        </span>
      </div>

      <textarea
        id="research-query"
        ref={inputRef}
        rows={2}
        value={value}
        maxLength={MAX_QUERY_CHARS}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={onKeyDown}
        placeholder={clarifying ? "Provide more detail to narrow down the research…" : "e.g. Analyse OpenAI's latest revenue figures and competitive positioning against Anthropic."}
        className="w-full resize-none rounded-sm border border-outline-variant bg-surface-container-lowest px-gutter-md py-gutter-sm font-body text-body-md text-on-surface placeholder:text-on-surface-variant focus:border-primary focus:outline-none disabled:opacity-60"
      />

      <div className="flex items-center justify-between gap-gutter-md">
        <span className="hidden font-body text-body-sm text-on-surface-variant sm:inline">
          {busy ? "Pipeline running…" : "Runs Clarity → Research → Validation → Synthesis"}
        </span>
        <button
          type="submit"
          disabled={!canSubmit}
          className="ml-auto inline-flex shrink-0 items-center justify-center gap-gutter-sm rounded-sm border border-primary bg-primary px-gutter-md py-gutter-sm text-on-primary transition-opacity duration-state-change ease-state-change hover:opacity-90 active:translate-y-px disabled:cursor-not-allowed disabled:opacity-40"
        >
          <span className="font-label text-label-lg">{busy ? "Running…" : clarifying ? "Submit Clarification" : "Run Research"}</span>
          <Icon name="arrow_forward" className="text-[16px]" />
        </button>
      </div>
    </form>
  );
}
