import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

/*
 * Reports are LLM output built from web content, so they are untrusted. react-markdown
 * does not render raw HTML (no rehype-raw) and its default urlTransform drops
 * javascript:/data: links, so the report cannot inject markup or script.
 */
const components: Components = {
  h1: ({ children }) => <h3 className="font-headline text-headline-md text-on-surface">{children}</h3>,
  h2: ({ children }) => <h4 className="pt-gutter-sm font-headline text-headline-md text-on-surface">{children}</h4>,
  h3: ({ children }) => <h5 className="font-title text-title-md text-on-surface">{children}</h5>,
  h4: ({ children }) => <h6 className="font-title text-title-md text-on-surface">{children}</h6>,
  p: ({ children }) => <p className="text-pretty font-body text-body-md text-on-surface">{children}</p>,
  ul: ({ children }) => <ul className="ml-gutter-lg list-disc space-y-gutter-xs font-body text-body-md text-on-surface marker:text-secondary">{children}</ul>,
  ol: ({ children }) => <ol className="ml-gutter-lg list-decimal space-y-gutter-xs font-body text-body-md text-on-surface marker:font-label marker:text-on-surface-variant">{children}</ol>,
  strong: ({ children }) => <strong className="font-semibold text-on-surface">{children}</strong>,
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noopener noreferrer" className="break-words text-secondary underline decoration-dotted underline-offset-2 hover:decoration-solid">
      {children}
    </a>
  ),
  code: ({ children }) => <code className="rounded-sm bg-surface-container-highest px-1 font-label text-label-sm">{children}</code>,
  blockquote: ({ children }) => <blockquote className="border-l-2 border-outline pl-gutter-md text-on-surface-variant">{children}</blockquote>,
  hr: () => <hr className="border-outline-variant" />,
  table: ({ children }) => (
    <div className="w-full overflow-x-auto rounded-sm border border-outline-variant bg-surface-container-lowest">
      <table className="w-full border-collapse text-left">{children}</table>
    </div>
  ),
  thead: ({ children }) => <thead className="border-b border-outline-variant bg-surface-container-low">{children}</thead>,
  tbody: ({ children }) => <tbody className="divide-y divide-outline-variant">{children}</tbody>,
  th: ({ children }) => <th className="px-gutter-md py-gutter-sm font-label text-label-sm uppercase text-on-surface-variant">{children}</th>,
  td: ({ children }) => <td className="px-gutter-md py-gutter-sm align-top font-body text-body-sm text-on-surface">{children}</td>,
};

export function Markdown({ text }: { text: string }) {
  return (
    <div className="flex max-w-prose flex-col gap-gutter-md">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {text}
      </ReactMarkdown>
    </div>
  );
}
