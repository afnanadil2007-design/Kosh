import { useState } from "react";
import { request } from "../shared/api";
import type { State } from "../shared/types";
import { Notice } from "../shared/controls";
import type { Ask } from "../overview/Overview";
import { Segmented } from "../ui/Segmented";
import { ArticleRow } from "./Article";
import { nameOf } from "./observations";
import { Leads, SaveLink } from "./Links";
import { PublicCompany } from "./PublicCompany";
import { Refresh } from "./Refresh";
import {
  COVERED,
  moment,
  useResearch,
  useSchedule,
  type ResearchState,
} from "./useResearch";

/** Why there is nothing to read, in the order someone would want to know. */
function quiet(
  state: State,
  data: ResearchState,
  last: ResearchState["tasks"][number] | undefined,
) {
  if (!data.supported_instruments.length)
    return state.sample
      ? "The investments in this sample are made up, so there is no news about them."
      : "Kosh only checks news for companies it can confirm, and none of your holdings is one yet.";
  if (!data.news_configured) return "News is off, so nothing is fetched.";
  if (!last) return "Nothing has been checked yet.";
  if (last.status === "refreshing") return "Checking now…";
  if (last.status === "error") return "The last check didn’t work.";
  return "The last check found nothing about your holdings.";
}

export function Research({ state, onAsk }: { state: State; onAsk: Ask }) {
  const { data, error, setError, read, running } = useResearch(state);
  const [note, setNote] = useState("");
  const [scheduled, setScheduled] = useSchedule(read, setNote);
  const [checking, setChecking] = useState<
    "news" | "public" | "reference" | null
  >(null);
  const [scope, setScope] = useState<"focus" | "all">("focus");
  if (!data)
    return (
      <div className="panel stack" data-focus="sources.research">
        {error ? <Notice error>{error}</Notice> : <span className="skeleton" />}
      </div>
    );

  const news = data.articles
    .filter((item) => item.category === "news")
    .sort((a, b) =>
      (b.published_at ?? b.published).localeCompare(
        a.published_at ?? a.published,
      ),
    );
  const reading = data.articles.filter((item) => item.category === "reference");
  const focus = state.setup.profile.interests;
  const focused = reading.filter((item) => item.interests.includes(focus));
  const shown = scope === "focus" && focused.length ? focused : reading;
  const last = data.tasks.find((task) => task.mode === "issuer-news");
  const { marketaux } = data;
  const old =
    !!data.last_news_success &&
    Date.now() - Date.parse(data.last_news_success) > 15 * 60 * 1000;
  const can = data.news_configured && data.supported_instruments.length > 0;
  const holdsCovered = state.portfolio.holdings.some(
    (item) => item.instrument === COVERED,
  );
  const row = (item: ResearchState["articles"][number]) => (
    <ArticleRow
      key={item.id}
      item={item}
      nameOf={(id) => nameOf(state, id).name}
      onAsk={() =>
        onAsk(
          {
            article_id: item.id,
            chart: "research",
            ...(item.category === "news" && item.exposures.length === 1
              ? { instrument: item.exposures[0] }
              : {}),
          },
          "Why is this article relevant?",
        )
      }
    />
  );

  const headlines = (
    <section key="news" className="panel stack" aria-labelledby="news">
      <div className="panel-head">
        <h2 id="news">News about what you hold</h2>
        {can && (
          <button
            type="button"
            className="secondary"
            disabled={!!running || !data.allowance.remaining_refreshes}
            onClick={() => setChecking("news")}
          >
            Check for news
          </button>
        )}
      </div>
      {news.length > 0 ? (
        <>
          {(old || !can || last?.status !== "completed") &&
            data.last_news_success && (
              <p className="muted small">
                {last?.status === "partial"
                  ? "Only part of the last check worked. "
                  : last?.status === "error"
                    ? "The latest check didn’t work, so these are older. "
                    : ""}
                Last checked {moment(data.last_news_success)}.
                {!can && " News is off, so nothing new is fetched."}
              </p>
            )}
          <ul className="rows articles">{news.map(row)}</ul>
        </>
      ) : (
        <p className="muted">{quiet(state, data, last)}</p>
      )}
      <div role="status">
        {running && (
          <p className="actions">
            {running.mode === "replay"
              ? "Loading the saved reading list."
              : "Checking public sources."}
            <button
              type="button"
              className="text-button"
              onClick={() =>
                void request(`/research/${running.id}/cancel`, {})
                  .then(read)
                  .catch((cause: Error) => setError(cause.message))
              }
            >
              Stop
            </button>
          </p>
        )}
        {note && <p>{note}</p>}
        {scheduled && (
          <p className="actions">
            Checking every six hours while this page is open.
            <button
              type="button"
              className="text-button"
              onClick={() => setScheduled(false)}
            >
              Stop repeating
            </button>
          </p>
        )}
      </div>
      {error && <Notice error>{error}</Notice>}
      {can && !data.allowance.remaining_refreshes && (
        <p className="muted small">
          You’ve used both checks for today. They reset at 5:30 am India time.
        </p>
      )}
      {holdsCovered && !news.length && (
        <p className="small">
          <a
            href="https://www.infosys.com/investors/news-events.html"
            target="_blank"
            rel="noreferrer noopener"
          >
            Infosys’s own announcements
          </a>{" "}
          open in a new tab.
        </p>
      )}
      <details className="more">
        <summary>How news works here</summary>
        <div className="stack-s muted small">
          <p>
            Kosh never looks for news by itself. You start each check, and you
            see what will be sent before anything leaves this computer.
          </p>
          <p>{data.news_coverage}</p>
          {last?.errors.map((message) => (
            <p key={message}>{message}</p>
          ))}
          {marketaux && marketaux.reason !== data.news_coverage && (
            <p>{marketaux.reason}</p>
          )}
          {marketaux?.remaining != null && (
            <p>
              {marketaux.remaining} of {marketaux.daily_limit} Marketaux
              requests are left today, shared by all your books.
            </p>
          )}
          {marketaux?.next_eligible_at && (
            <p>
              You can check again after {moment(marketaux.next_eligible_at)}.
            </p>
          )}
          {marketaux?.reset_at && (
            <p>
              The Marketaux allowance resets on {moment(marketaux.reset_at)}.
            </p>
          )}
        </div>
      </details>
    </section>
  );
  const guides = (
    <section key="guides" className="panel stack" aria-labelledby="reading">
      <div className="panel-head">
        <h2 id="reading">Background reading</h2>
        {focused.length > 0 && focused.length < reading.length && (
          <Segmented
            label="Which articles"
            options={[
              ["focus", "Your focus"],
              ["all", "All"],
            ]}
            value={scope}
            onChange={setScope}
          />
        )}
      </div>
      <p className="muted small">
        General guides from US regulators, picked because they relate to what
        you hold. They aren’t advice, and US rules differ from India’s.
      </p>
      {shown.length ? (
        <ul className="rows articles">{shown.map(row)}</ul>
      ) : (
        <p className="muted">Nothing matches what you hold yet.</p>
      )}
      <div className="actions">
        <SaveLink state={state} onSaved={read} />
        <button
          type="button"
          className="text-button muted"
          disabled={!!running || !data.allowance.remaining_refreshes}
          onClick={() => setChecking("reference")}
        >
          {data.mode === "replay" ? "Reload the list" : "Update the list"}
        </button>
      </div>
      {data.discovery_configured && holdsCovered && (
        <Leads tasks={data.tasks} onChecked={read} />
      )}
    </section>
  );
  return (
    <div className="split" data-focus="sources.research">
      {/* The wider column goes to whichever has something to read. */}
      {news.length ? (
        [headlines, guides]
      ) : (
        <>
          {guides}
          <div className="stack" key="news-side">
            {data.public_company && (
              <PublicCompany
                data={data}
                company={data.public_company}
                sample={state.sample}
                running={!!running}
                onCheck={() => setChecking("public")}
                onChanged={read}
              />
            )}
            {headlines}
          </div>
        </>
      )}
      {checking && (
        <Refresh
          kind={checking}
          data={data}
          scheduled={scheduled}
          onClose={() => setChecking(null)}
          onStarted={async (result, repeat) => {
            setChecking(null);
            setNote(
              result === "cached"
                ? "Your last check is recent enough, so nothing new was requested."
                : "",
            );
            if (repeat) setScheduled(true);
            await read();
          }}
        />
      )}
    </div>
  );
}
