import type { InputHTMLAttributes } from "react";
import { inWords } from "./format";

/** A box for an amount in rupees, with large ones also in words. */
export function MoneyBox({
  value,
  onValue,
  ...input
}: {
  value: string;
  onValue: (value: string) => void;
} & Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange">) {
  const words = inWords(value);
  return (
    <span className="money-input" data-words={words ? "" : undefined}>
      <span aria-hidden="true">₹</span>
      <input
        {...input}
        inputMode="decimal"
        autoComplete="off"
        value={value}
        onChange={(event) => onValue(event.target.value)}
      />
      {words && (
        <span className="in-words" aria-hidden="true">
          {words}
        </span>
      )}
    </span>
  );
}
