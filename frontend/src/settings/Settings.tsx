import type { Session } from "../assistant/session";
import { useStore } from "../app/store";
import { theme } from "../app/theme";
import type { State } from "../shared/types";
import { Segmented } from "../ui/Segmented";
import { Answers } from "./Answers";
import { Connection } from "./Connection";
import { Memory } from "./Memory";
import { NewsConnection } from "./NewsConnection";
import "./settings.css";

export type Reload = () => Promise<State>;

/** Everything a person told Kosh or can switch, and what it keeps. */
export default function Settings({
  state,
  session,
  reload,
}: {
  state: State;
  session: Session;
  reload: Reload;
}) {
  const { choice } = useStore(theme);
  return (
    <div className="settings">
      <Answers state={state} reload={reload} />
      <div className="settings-side">
        <Connection state={state} session={session} />
        <NewsConnection />
        <section
          className="panel stack-s"
          data-focus="profile.appearance"
          aria-labelledby="appearance"
        >
          <h2 id="appearance">Appearance</h2>
          <Segmented
            label="Colour theme"
            value={choice}
            options={[
              ["system", "Match device"],
              ["light", "Light"],
              ["dark", "Dark"],
            ]}
            onChange={theme.choose}
          />
        </section>
        <Memory state={state} session={session} reload={reload} />
      </div>
    </div>
  );
}
