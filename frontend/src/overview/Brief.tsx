import { useEffect, useState } from "react";
import type { components } from "../schema";
import { connections } from "../app/connections";
import { useStore } from "../app/store";
import { workspace } from "../app/workspace";
import { request } from "../shared/api";
import type { State } from "../shared/types";
import { PublicHeadlines } from "../sources/PublicCompany";
import { moment } from "../sources/useResearch";
import { StatusLabel } from "../ui/Status";
import type { Ask } from "./Overview";

type Research = components["schemas"]["ResearchOverview"];

/** Saved headlines about what you hold. It never fetches anything by itself. */
export function Brief({ state, onAsk }: { state: State; onAsk: Ask }) {
  const [data, setData] = useState<Research | null>(null);
  const [error, setError] = useState("");
  const { now } = useStore(connections);
  useEffect(() => void connections.read(), []);
  useEffect(() => {
    const stop = new AbortController();
    request<Research>("/research", undefined, stop.signal)
      .then(setData)
      .catch((cause: Error) => {
        if (!stop.signal.aborted) setError(cause.message);
      });
    return () => stop.abort();
  }, [state.setup.book_id, state.setup.revision]);

  const news = (data?.articles ?? [])
    .filter((item) => item.category === "news")
    .sort((a, b) =>
      (b.published_at ?? b.published).localeCompare(
        a.published_at ?? a.published,
      ),
    )
    .slice(0, 3);
  const outside = data?.public_company;
  return (
    <section
      className="panel stack"
      aria-labelledby="brief"
      data-focus="overview.brief"
    >
      <div className="panel-head">
        <h2 id="brief">Market brief</h2>
        {now && (
          <button
            type="button"
            className="status-button"
            aria-label={`News connection: ${now.news.label}`}
            onClick={() => workspace.show("profile.news")}
          >
            <StatusLabel connection={now.news} />
          </button>
        )}
      </div>
      {!data && !error && <span className="skeleton" />}
      {error && <p className="muted">{error}</p>}
      {data && !news.length && (
        <p className="muted">
          {data.supported_instruments.length
            ? "No saved headlines about your holdings yet."
            : state.sample
              ? "The investments in this sample are made up, so there’s no news about them."
              : "None of your holdings is a listed company Kosh can check."}
        </p>
      )}
      {!!outside?.articles.length && !news.length && (
        <div className="stack-s">
          <h3>{outside.name}, a real listed company</h3>
          <PublicHeadlines company={outside} limit={3} />
          {outside.last_checked && (
            <p className="muted small">
              Checked {moment(outside.last_checked)}. Not part of this book.
            </p>
          )}
        </div>
      )}
      {news.length > 0 && (
        <ul className="rows headlines">
          {news.map((item) => (
            <li key={item.id}>
              <a href={item.url} target="_blank" rel="noreferrer noopener">
                {item.title}
              </a>
              <p className="muted small">
                {item.publisher}, {moment(item.published_at ?? item.published)}
                {item.edition !== "marketaux-private" && (
                  <button
                    type="button"
                    className="text-button"
                    onClick={() =>
                      onAsk(
                        { article_id: item.id, chart: "research" },
                        "Why is this article relevant?",
                      )
                    }
                  >
                    Ask about it
                  </button>
                )}
              </p>
            </li>
          ))}
        </ul>
      )}
      <div className="actions">
        <button
          type="button"
          className="text-button"
          onClick={() => workspace.show("sources.research")}
        >
          {outside && !news.length
            ? `See news on ${outside.name}`
            : "News and research"}
        </button>
      </div>
    </section>
  );
}
