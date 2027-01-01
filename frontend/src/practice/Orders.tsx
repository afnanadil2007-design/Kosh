import { Ban, Check, Clock, X, type LucideIcon } from "lucide-react";
import { request } from "../shared/api";
import { download } from "../ui/download";
import { day, inr, naming, time } from "../ui/format";
import { OUTCOMES, status, title, type Account, type Order } from "./order";

const MARKS: Partial<Record<Order["status"], LucideIcon>> = {
  filled: Check,
  refused: Ban,
  cancelled: X,
};

export type Act = (order: Order, act: "again" | "cancel" | "retry") => void;

function Row({
  order,
  working,
  onAct,
  onPick,
  onAsk,
}: {
  order: Order;
  working: boolean;
  onAct: Act;
  onPick: () => void;
  onAsk: () => void;
}) {
  const Mark = MARKS[order.status] ?? Clock;
  const { name } = naming(order.instrument, order.name);
  const some = Number(order.filled) > 0;
  return (
    <li
      className="order"
      data-order={order.id}
      data-entity={order.id}
      data-status={order.status}
    >
      <span className="order-mark" aria-hidden="true">
        <Mark size={15} />
      </span>
      <div>
        <h3 tabIndex={-1}>{title(order)}</h3>
        <p className="small muted">
          {name} · {status(order)}
        </p>
      </div>
      {some && (
        <p className="num">
          <strong>{inr(order.settled)}</strong>
          <small>{order.side === "buy" ? "paid" : "received"}</small>
        </p>
      )}
      <div className="stack-s order-body">
        {some && order.filled !== order.units && (
          <span className="goal-track" aria-hidden="true">
            <span
              style={{
                width: `${(Number(order.filled) / Number(order.units)) * 100}%`,
              }}
            />
          </span>
        )}
        {order.note && <p className="small">{order.note}</p>}
        {order.open && (
          <div className="actions">
            <button
              type="button"
              className="secondary"
              disabled={working}
              onClick={() => onAct(order, order.stuck ? "retry" : "again")}
            >
              {order.status === "queued" ? "Send it" : "Check again"}
            </button>
            {!order.cancelling && (
              <button
                type="button"
                className="text-button muted"
                disabled={working}
                onClick={() => onAct(order, "cancel")}
              >
                {some ? "Cancel the rest" : "Cancel it"}
              </button>
            )}
          </div>
        )}
        <details
          className="order-more"
          onToggle={(event) => event.currentTarget.open && onPick()}
        >
          <summary>Details</summary>
          <dl className="facts small-facts">
            <div>
              <dt>Price a unit</dt>
              <dd>{inr(order.price)}</dd>
            </div>
            <div>
              <dt>Fee so far</dt>
              <dd>{inr(order.fee)}</dd>
            </div>
            <div>
              <dt>The broker was told to</dt>
              <dd>
                {OUTCOMES[order.outcome]?.choice ?? "Wait before filling"}
              </dd>
            </div>
            <div>
              <dt>Placed</dt>
              <dd>
                {day(order.created_at)}, {time(order.created_at)}
              </dd>
            </div>
          </dl>
          <div className="actions">
            <button type="button" className="text-button" onClick={onAsk}>
              Ask about it
            </button>
            <button
              type="button"
              className="text-button"
              onClick={() =>
                void request(`/paper/orders/${order.id}`).then((record) =>
                  download(`kosh-practice-order-${order.id}.json`, record),
                )
              }
            >
              Download its record
            </button>
          </div>
        </details>
      </div>
    </li>
  );
}

export function Orders({
  account,
  working,
  onAct,
  onPick,
  onAsk,
}: {
  account: Account;
  /** The order Kosh is asking the pretend broker about. */
  working: string;
  onAct: Act;
  onPick: (order: Order) => void;
  onAsk: (order: Order) => void;
}) {
  const earlier = account.order_count - account.orders.length;
  return (
    <section
      className="panel stack-s"
      data-focus="paper.orders"
      aria-labelledby="orders"
    >
      <h2 id="orders">Orders</h2>
      {account.orders.length ? (
        <ol className="rows orders">
          {account.orders.map((order) => (
            <Row
              key={order.id}
              order={order}
              working={working === order.id}
              onAct={onAct}
              onPick={() => onPick(order)}
              onAsk={() => onAsk(order)}
            />
          ))}
        </ol>
      ) : (
        <p className="muted">
          None yet. Buy a few units first. Then try one where only half fills,
          to see how an open order behaves.
        </p>
      )}
      {earlier > 0 && (
        <p className="small quiet">
          {earlier} older {earlier === 1 ? "order isn’t" : "orders aren’t"}{" "}
          listed.
        </p>
      )}
    </section>
  );
}
