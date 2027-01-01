import { useState } from "react";
import { connections } from "../app/connections";
import { Modal, TaskForm } from "../shared/controls";

const AI = {
  title: "Turn on hosted AI",
  submit: "Turn on hosted AI",
  facts: [
    ["free_plan", "This key is on Groq’s free plan, with billing off."],
    ["zero_retention", "Zero data retention is on in Groq’s settings."],
    [
      "fictional_only",
      "Questions I ask in the fictional sample book, with a few checked figures from it, may go to Groq.",
    ],
  ],
  limits:
    "Kosh sends at most two requests a minute and 30 an hour. It never switches to a paid plan or another model.",
} as const;

const NEWS = {
  title: "Turn on news",
  submit: "Turn on news",
  facts: [
    ["free_plan", "This is Marketaux’s free plan, with no card or billing."],
    ["only_kosh_uses_it", "Nothing else uses this token."],
    [
      "terms_allow_private_display",
      "Its terms allow showing headlines privately, with the publisher named.",
    ],
  ],
  limits:
    "Kosh sends at most 12 requests a day, and only when you press the button to check.",
} as const;

/** Permission is given once. It holds over restarts and resets until it is withdrawn. */
export function Allow({
  which,
  onDone,
}: {
  which: "ai" | "news";
  onDone?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [agreed, setAgreed] = useState<string[]>([]);
  const { title, submit, facts, limits } = which === "ai" ? AI : NEWS;
  return (
    <>
      <button
        type="button"
        className="secondary"
        onClick={() => {
          setAgreed([]);
          setOpen(true);
        }}
      >
        {title}
      </button>
      {open && (
        <Modal title={title} onClose={() => setOpen(false)}>
          <TaskForm
            submit={submit}
            onSubmit={async () => {
              if (agreed.length < facts.length)
                throw new Error("Tick each line once you’ve checked it.");
              await connections.allow(which);
              setOpen(false);
              onDone?.();
            }}
          >
            <p className="muted">
              You do this once. It stays on after a restart or a reset, until
              you withdraw it here. Turning it on sends nothing.
            </p>
            {facts.map(([key, text]) => (
              <label key={key} className="tick">
                <input
                  type="checkbox"
                  checked={agreed.includes(key)}
                  onChange={(event) =>
                    setAgreed(
                      event.target.checked
                        ? [...agreed, key]
                        : agreed.filter((item) => item !== key),
                    )
                  }
                />
                <span>{text}</span>
              </label>
            ))}
            <p className="muted small">{limits}</p>
          </TaskForm>
        </Modal>
      )}
    </>
  );
}

export function Withdraw({
  which,
  onDone,
}: {
  which: "ai" | "news";
  onDone?: () => void;
}) {
  const [problem, setProblem] = useState("");
  return (
    <>
      <button
        type="button"
        className="text-button"
        onClick={() => {
          setProblem("");
          connections
            .withdraw(which)
            .then(onDone)
            .catch((cause: Error) => setProblem(cause.message));
        }}
      >
        Withdraw permission
      </button>
      {problem && <p className="notice error">{problem}</p>}
    </>
  );
}
