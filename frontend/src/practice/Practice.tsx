import { useEffect, useRef, useState } from "react";
import { useStore } from "../app/store";
import { spotlight, workspace } from "../app/workspace";
import { request } from "../shared/api";
import type { State } from "../shared/types";
import type { Ask } from "../overview/Overview";
import { naming } from "../ui/format";
import { Example } from "./Example";
import { Opening } from "./Opening";
import { status, title, type Order } from "./order";
import { Path } from "./Path";
import { Orders, type Act } from "./Orders";
import { Summary } from "./Summary";
import { Ticket } from "./Ticket";
import { useAccounts } from "./useAccounts";
import "./practice.css";

const spoken = (order: Order) =>
  `${title(order)} of ${naming(order.instrument, order.name).name}. ${status(order)}. ${order.note}`;

/** Orders with pretend money, in an account that never touches the real records. */
export default function Practice({
  state,
  onAsk,
}: {
  state: State;
  onAsk: Ask;
}) {
  const { handoff, practice } = useStore(workspace);
  const { accounts, error, load, settle } = useAccounts();
  const [wanted, setWanted] = useState<typeof handoff>(null);
  const [opening, setOpening] = useState(false);
  const [working, setWorking] = useState("");
  const [problem, setProblem] = useState("");
  /** The order to move to once it is drawn. */
  const [settled, setSettled] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const account =
    accounts?.find((item) => item.id === practice?.account) ?? accounts?.[0];
  const order = account?.orders.find((item) => item.id === practice?.order);

  // Strategy Studio sent someone here to practise with the test on its screen.
  useEffect(() => {
    if (!handoff || !accounts) return;
    const own = accounts.find((item) => item.run === handoff.run);
    workspace.set({
      handoff: null,
      practice: own ? { account: own.id } : practice,
    });
    if (own) return;
    setWanted(handoff);
    setOpening(true);
  }, [handoff, accounts, practice]);
  useEffect(() => {
    const row = Array.from(
      root.current?.querySelectorAll<HTMLElement>("[data-order]") ?? [],
    ).find((element) => element.dataset.order === settled);
    if (!row) return;
    row.querySelector("h3")?.focus({ preventScroll: true });
    spotlight(row);
    setSettled("");
  }, [settled, accounts]);

  if (!accounts)
    return error ? (
      <div className="notice error" role="alert">
        <p>{error}</p>
        <button
          type="button"
          className="text-button"
          onClick={() => void load()}
        >
          Try again
        </button>
      </div>
    ) : (
      <div className="practice" role="status">
        <span className="sr-only">Opening your practice account…</span>
        <span className="skeleton" style={{ height: 320 }} />
        <span className="skeleton" style={{ height: 320 }} />
      </div>
    );
  const tested = state.runs.some((run) => run.report);
  if (!account || opening)
    return (
      <>
        <div className="panel practice-start">
          <Opening
            state={state}
            wanted={wanted}
            taken={accounts.map((item) => item.name)}
            onCancel={account && (() => setOpening(false))}
            onOpened={async (opened) => {
              workspace.set({ practice: { account: opened.id } });
              await load();
              setOpening(false);
              setWanted(null);
            }}
          />
          <Example />
        </div>
        {!accounts.length && <Path ready={tested} />}
      </>
    );

  const pick = (chosen: Order) =>
    workspace.set({ practice: { account: account.id, order: chosen.id } });
  const act: Act = (chosen, what) => {
    setWorking(chosen.id);
    setProblem("");
    const first =
      what === "again"
        ? Promise.resolve()
        : request(`/paper/orders/${chosen.id}/${what}`, {});
    first
      .then(() => settle(what === "again"))
      .then(() => {
        pick(chosen);
        setSettled(chosen.id);
      })
      .catch((cause: Error) => setProblem(cause.message))
      .finally(() => setWorking(""));
  };

  return (
    <div className="practice" ref={root}>
      <p className="sr-only" role="status">
        {order && spoken(order)}
      </p>
      <Summary
        state={state}
        account={account}
        accounts={accounts}
        onSwitch={(id) => workspace.set({ practice: { account: id } })}
        onOpenTest={
          state.runs.some((run) => run.id === account.run && run.report)
            ? () => {
                workspace.set({
                  result: { run: account.run! },
                  testing: false,
                });
                workspace.go("lab");
              }
            : undefined
        }
        onPause={(halted) =>
          void request(`/paper/${account.id}/halt`, { halted })
            .then(load)
            .catch((cause: Error) => setProblem(cause.message))
        }
        onAnother={() => setOpening(true)}
      />
      <Ticket
        account={account}
        onPlaced={async (placed) => {
          pick(placed);
          try {
            await settle();
          } finally {
            // Even if it couldn't be sent, the order is recorded and can be sent from the list.
            await load();
            setSettled(placed.id);
          }
        }}
      />
      <div className="stack">
        {(problem || error) && (
          <p className="notice error" role="alert">
            {problem || error}
          </p>
        )}
        <Orders
          account={account}
          working={working}
          onAct={act}
          onPick={pick}
          onAsk={(chosen) => {
            pick(chosen);
            onAsk({}, "What happened to this order?");
          }}
        />
      </div>
    </div>
  );
}
