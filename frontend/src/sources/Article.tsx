import type { components } from "../schema";
import { day, time } from "../ui/format";

type Item = components["schemas"]["ResearchOverview"]["articles"][number];

/** How a news item relates to a holding, and how much that tells anyone. */
const RELATION: Record<string, [string, (company: string) => string]> = {
  "company-subject": [
    "About the company",
    (company) =>
      `The headline names ${company}. Read the publisher’s report for what changed and when it takes effect.`,
  ],
  "sector-context": [
    "About its sector",
    () =>
      "This is a sector story. The publisher linked it to your holding, but what happens across an industry may not apply to one company.",
  ],
  "market-context": [
    "About the market",
    () =>
      "This is a wider market update. It doesn’t show that anything changed at the company you hold.",
  ],
};
const OTHER: [string, (company: string) => string] = [
  "Mentions a holding",
  () =>
    "The publisher tagged a company you hold. Check whether the story is about it or only mentions it.",
];

export function ArticleRow({
  item,
  nameOf,
  onAsk,
}: {
  item: Item;
  nameOf: (instrument: string) => string;
  onAsk: () => void;
}) {
  const news = item.category === "news";
  const companies = item.exposures.map(nameOf).join(", ");
  const [relation, why] = item.quote
    ? ["Official filing", () => item.why]
    : (RELATION[item.relationship] ?? OTHER);
  const borrowed = item.edition === "marketaux-private";
  return (
    <li>
      <a href={item.url} target="_blank" rel="noreferrer noopener">
        {item.title}
      </a>
      <p className="muted small">
        {item.publisher},{" "}
        <time dateTime={item.published_at ?? item.published}>
          {item.published_at
            ? `published ${day(item.published_at)}, ${time(item.published_at)}`
            : `published ${day(item.published)}`}
        </time>
        {news && (
          <>
            {". "}
            {relation}: {companies}
            {borrowed && ", via Marketaux"}
          </>
        )}
      </p>
      {item.summary && <p className="small">{item.summary}</p>}
      <div className="article-foot">
        <details>
          <summary>Why it’s here</summary>
          <div className="stack-s muted small">
            <p>{news ? why(companies) : item.why}</p>
            {item.quote && <blockquote>{item.quote}</blockquote>}
            {news && !item.published_at && (
              <p>The publisher gave a date but no time.</p>
            )}
            <p>
              {item.rights} {item.mode === "replay" ? "Checked" : "Fetched"}{" "}
              {day(item.fetched_at)}.
            </p>
          </div>
        </details>
        {!borrowed && (
          <button type="button" className="text-button" onClick={onAsk}>
            Ask about it
          </button>
        )}
      </div>
    </li>
  );
}
