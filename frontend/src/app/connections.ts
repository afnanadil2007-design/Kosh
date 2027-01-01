import type { components } from "../schema";
import { request } from "../shared/api";
import { Store } from "./store";

export type Connection = components["schemas"]["Connection"];
type Both = components["schemas"]["Connections"];

/** How a state should look. Only a connection that works right now is ever green. */
export const toneOf = (state: Connection["state"]) =>
  state === "on" || state === "ready"
    ? "good"
    : ["needs_approval", "ended", "limited", "blocked"].includes(state)
      ? "care"
      : [
            "invalid_key",
            "missing_key",
            "unreachable",
            "model_unavailable",
          ].includes(state)
        ? "bad"
        : "quiet";

/** The server's own account of each connection. Reading it never contacts a provider. */
class ConnectionStore extends Store<{ now: Both | null; error: string }> {
  private latest = 0;

  private async take(answer: Promise<Both>) {
    const mine = ++this.latest;
    try {
      const now = await answer;
      if (mine === this.latest) this.set({ now, error: "" });
    } catch (cause) {
      if (mine === this.latest) this.set({ error: (cause as Error).message });
      throw cause;
    }
  }

  read = () => this.take(request<Both>("/connections")).catch(() => undefined);
  choose = (choice: { mode?: "auto" | "local"; news?: boolean }) =>
    this.take(request<Both>("/connections", choice));
  /** Called only once every line of the form is ticked. */
  allow = (which: "ai" | "news") =>
    this.take(
      which === "ai"
        ? request<Both>("/connections/allow-ai", {
            free_plan: true,
            zero_retention: true,
            fictional_only: true,
          } satisfies components["schemas"]["AIPermission"])
        : request<Both>("/connections/allow-news", {
            free_plan: true,
            only_kosh_uses_it: true,
            terms_allow_private_display: true,
          } satisfies components["schemas"]["NewsPermission"]),
    );
  withdraw = (which: "ai" | "news") =>
    this.take(request<Both>("/connections/withdraw", { which }));
}

export const connections = new ConnectionStore({ now: null, error: "" });
