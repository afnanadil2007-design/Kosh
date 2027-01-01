import { useEffect } from "react";
import { connections } from "../app/connections";
import { useStore } from "../app/store";
import { workspace } from "../app/workspace";
import { Allow } from "../settings/Permission";
import { StatusDetail, StatusLabel } from "../ui/Status";
import { moment, type ResearchState } from "./useResearch";

type Company = NonNullable<ResearchState["public_company"]>;

export function PublicHeadlines({
  company,
  limit,
}: {
  company: Company;
  limit?: number;
}) {
  return (
    <ul className="rows articles">
      {company.articles.slice(0, limit).map((item) => (
        <li key={item.id}>
          <a href={item.url} target="_blank" rel="noreferrer noopener">
            {item.title}
          </a>
          <p className="muted small">
            {item.publisher},{" "}
            <time dateTime={item.published_at ?? item.published}>
              {moment(item.published_at ?? item.published)}
            </time>
          </p>
        </li>
      ))}
    </ul>
  );
}

/** Real headlines about one listed company, when the book holds nothing Kosh can check. */
export function PublicCompany({
  data,
  company,
  sample,
  running,
  onCheck,
  onChanged,
}: {
  data: ResearchState;
  company: Company;
  sample: boolean;
  running: boolean;
  onCheck: () => void;
  onChanged: () => Promise<void>;
}) {
  const { now } = useStore(connections);
  useEffect(() => void connections.read(), [data]);
  const news = now?.news;
  return (
    <section className="panel stack" aria-labelledby="public-company">
      <div className="panel-head">
        <h2 id="public-company">A real company: {company.name}</h2>
        {news && <StatusLabel connection={news} />}
      </div>
      <p className="muted small">
        {sample
          ? "The investments in this sample are made up. This is a real listed company, kept apart from the book."
          : "This book doesn’t hold it. It’s the one company whose public listing Kosh has verified."}
      </p>
      {company.articles.length > 0 ? (
        <PublicHeadlines company={company} />
      ) : (
        company.last_checked && (
          <p>The provider had no recent headlines. The connection worked.</p>
        )
      )}
      {company.last_checked && (
        <p className="muted small">
          Checked {moment(company.last_checked)}, via Marketaux.
        </p>
      )}
      {news && news.state !== "ready" && <StatusDetail connection={news} />}
      <div className="actions">
        {news?.state === "ready" && (
          <button
            type="button"
            className="secondary"
            disabled={running || !data.allowance.remaining_refreshes}
            onClick={onCheck}
          >
            Check {company.name} news
          </button>
        )}
        {news?.permission === "needed" && (
          <Allow which="news" onDone={() => void onChanged()} />
        )}
        <button
          type="button"
          className="text-button"
          onClick={() => workspace.show("profile.news")}
        >
          News connection
        </button>
      </div>
    </section>
  );
}
