import { useEffect, useId, useRef, useState } from "react";
import type { ReactNode, FormEvent } from "react";
import { X } from "lucide-react";
import { MoneyBox } from "../ui/MoneyBox";
import { leave } from "../ui/motion";
export function Notice({
  children,
  error = false,
}: {
  children: ReactNode;
  error?: boolean;
}) {
  return (
    <div
      className={`notice ${error ? "error" : ""}`}
      role={error ? "alert" : "status"}
    >
      {children}
    </div>
  );
}
export function Field({
  label,
  hint,
  error,
  children,
}: {
  label: string;
  hint?: string;
  /** What is wrong with the value. It takes the hint's place until it is fixed. */
  error?: string;
  children: (props: {
    id: string;
    "aria-describedby"?: string;
    "aria-invalid"?: true;
  }) => ReactNode;
}) {
  const id = useId();
  const note = error || hint;
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {children({
        id,
        "aria-describedby": note ? `${id}-note` : undefined,
        "aria-invalid": error ? true : undefined,
      })}
      {note && (
        <small id={`${id}-note`} className={error && "wrong"}>
          {note}
        </small>
      )}
    </div>
  );
}
export function MoneyInput({
  label,
  value,
  onChange,
  hint,
  scale = "target",
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  hint?: string;
  scale?: "target" | "contribution";
}) {
  return (
    <Field
      label={label}
      hint={hint ?? "INR · enter a precise amount, or use a shortcut."}
    >
      {(p) => (
        <>
          <MoneyBox
            {...p}
            value={value}
            onValue={(typed) => onChange(typed.replaceAll(",", ""))}
          />
          <div className="shortcuts">
            {(scale === "contribution"
              ? [
                  ["₹1,000", "1000"],
                  ["₹5,000", "5000"],
                  ["₹10,000", "10000"],
                ]
              : [
                  ["1 lakh", "100000"],
                  ["10 lakh", "1000000"],
                  ["1 crore", "10000000"],
                ]
            ).map(([name, n]) => (
              <button type="button" key={name} onClick={() => onChange(n!)}>
                {name}
              </button>
            ))}
          </div>
        </>
      )}
    </Field>
  );
}
export function Choices<T extends string>({
  legend,
  value,
  options,
  onChange,
  hint,
  tiles = false,
}: {
  legend: string;
  value: T;
  options: [T, string, ReactNode?][];
  onChange: (v: T) => void;
  hint?: string;
  /** Lays short options out side by side. */
  tiles?: boolean;
}) {
  const id = useId();
  return (
    <fieldset className={tiles ? "choices tiles" : "choices"}>
      <legend>{legend}</legend>
      {hint && <p>{hint}</p>}
      <div>
        {options.map(([key, title, detail]) => (
          <label key={key} className={value === key ? "chosen" : ""}>
            <input
              type="radio"
              name={id}
              value={key}
              checked={key === value}
              onChange={() => onChange(key)}
              aria-label={title}
            />
            <span>
              <strong>{title}</strong>
              {detail && <small>{detail}</small>}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
export function TaskForm({
  children,
  submit,
  onSubmit,
  pending = "Saving…",
  secondary = false,
  beside,
}: {
  children?: ReactNode;
  submit: string;
  onSubmit: () => Promise<void>;
  pending?: string;
  secondary?: boolean;
  /** A second choice, shown next to the main button. */
  beside?: ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const problem = useRef<HTMLDivElement>(null);
  // The reason can be further down than the button that was pressed.
  useEffect(() => {
    if (error) problem.current?.scrollIntoView({ block: "nearest" });
  }, [error]);
  async function handle(e: FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      await onSubmit();
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className="stack" onSubmit={(e) => void handle(e)} aria-busy={busy}>
      {children}
      <div ref={problem} className="problem" hidden={!error}>
        {error && <Notice error>{error}</Notice>}
      </div>
      <div className="actions">
        <button className={secondary ? "secondary" : "primary"} disabled={busy}>
          {busy ? pending : submit}
        </button>
        {beside}
      </div>
    </form>
  );
}
export function Modal({
  title,
  children,
  onClose,
  wide = false,
}: {
  title: string;
  children: ReactNode;
  onClose: () => void;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const leaving = useRef(false);
  const close = () => {
    if (leaving.current) return;
    leaving.current = true;
    void leave(ref.current).then(onClose);
  };
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const modal = ref.current;
    modal?.showModal();
    return () => {
      modal?.close();
      previous?.focus();
    };
  }, []);
  return (
    <dialog
      className={wide ? "wide" : undefined}
      ref={ref}
      aria-labelledby={id}
      onKeyDown={(event) => {
        if (event.key !== "Tab") return;
        const controls = Array.from(
          event.currentTarget.querySelectorAll<HTMLElement>(
            'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),summary,[tabindex="0"]',
          ),
        ).filter((element) => element.getClientRects().length > 0);
        const first = controls[0],
          last = controls.at(-1);
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus();
        }
      }}
      onCancel={(e) => {
        e.preventDefault();
        e.stopPropagation();
        close();
      }}
    >
      <header>
        <h2 id={id}>{title}</h2>
        <button
          type="button"
          className="icon-button"
          onClick={close}
          aria-label="Close dialog"
        >
          <X size={20} />
        </button>
      </header>
      {children}
    </dialog>
  );
}
