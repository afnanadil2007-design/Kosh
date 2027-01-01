import { useEffect, useState } from "react";
import { connections } from "../app/connections";
import { useStore } from "../app/store";
import { workspace } from "../app/workspace";
import { Segmented } from "../ui/Segmented";
import { StatusDetail, StatusLabel } from "../ui/Status";
import { Allow, Withdraw } from "./Permission";

/** News has its own key, switch and limits. It works the same with AI on or off. */
export function NewsConnection() {
  const { now, error } = useStore(connections);
  const [problem, setProblem] = useState("");
  useEffect(() => void connections.read(), []);
  const news = now?.news;
  const { permission } = news ?? {};
  return (
    <section
      className="panel stack-s"
      data-focus="profile.news"
      aria-labelledby="news-connection"
    >
      <div className="panel-head">
        <h2 id="news-connection">News connection</h2>
        {news && <StatusLabel connection={news} />}
      </div>
      {news ? (
        <StatusDetail connection={news} />
      ) : error ? (
        <p className="notice error">{error}</p>
      ) : (
        <span className="skeleton" />
      )}
      {news && permission === "given" && (
        <Segmented
          label="News checks"
          value={news.state === "off" ? "off" : "on"}
          options={[
            ["on", "Allowed"],
            ["off", "Off"],
          ]}
          onChange={(value) => {
            setProblem("");
            connections
              .choose({ news: value === "on" })
              .catch((cause: Error) => setProblem(cause.message));
          }}
        />
      )}
      {problem && <p className="notice error">{problem}</p>}
      <p className="muted small">
        Kosh never looks for news by itself. You start each check, and only a
        company’s public listing is sent.
      </p>
      <div className="actions">
        {permission === "needed" && <Allow which="news" />}
        <button
          type="button"
          className="text-button"
          onClick={() => workspace.show("sources.research")}
        >
          Open news and research
        </button>
        {permission === "given" && <Withdraw which="news" />}
      </div>
    </section>
  );
}
