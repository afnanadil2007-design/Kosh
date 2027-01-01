const rupees = (digits: number) =>
  new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  });
const exact = rupees(2);
const whole = rupees(0);
/** ₹100 or ₹14.40, and never ₹14.4. */
const short = (value: number) =>
  (Number.isInteger(value) ? whole : exact).format(value);

/** Amounts arrive as decimal text. They are only formatted here, never added or multiplied. */
export const inr = (value: string | null | undefined) =>
  value == null ? "Unknown" : short(Number(value));
/** A projection has no meaningful paise. */
export const inrWhole = (value: string | null | undefined) =>
  value == null ? "Unknown" : whole.format(Number(value));
/** A real minus sign, and a plus where the direction matters. */
export const signed = (value: string) => {
  const amount = Number(value);
  return `${amount > 0 ? "+" : amount < 0 ? "−" : ""}${short(Math.abs(amount))}`;
};
export const percent = (value: string | null | undefined, sign = false) => {
  if (value == null) return "Unknown";
  const number = Number(value);
  const size = `${Math.abs(number).toLocaleString("en-IN", { maximumFractionDigits: 2 })}%`;
  return `${number < 0 ? "−" : sign && number > 0 ? "+" : ""}${size}`;
};
/** “fell 10%”, “rose 5%” or “stayed the same”. */
export const moved = (value: string) => {
  const number = Number(value);
  return number === 0
    ? "stayed the same"
    : `${number < 0 ? "fell" : "rose"} ${percent(String(Math.abs(number)))}`;
};
/** The one spelling of a percentage that both sides hash and compare. */
export const percentText = (value: number) => String(Number(value.toFixed(2)));

/** A book's day is India's, whether the value is a plain date or the exact moment it was saved. */
const timeZone = "Asia/Kolkata";
const days = new Intl.DateTimeFormat("en-IN", {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone,
});
export const day = (value: string | null | undefined) =>
  value ? days.format(new Date(value)) : "Not recorded";
const months = new Intl.DateTimeFormat("en-IN", {
  month: "short",
  year: "numeric",
  timeZone,
});
export const month = (value: string) => months.format(new Date(value));
const clock = new Intl.DateTimeFormat("en-IN", {
  hour: "numeric",
  minute: "2-digit",
  timeZone,
});
export const time = (value: string | number) => clock.format(new Date(value));
const fields = new Intl.DateTimeFormat("en-CA", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  timeZone,
});
/** The same day written as date fields write it, 2026-12-26, so that two can be compared. */
export const dateField = (value: string | number) =>
  fields.format(new Date(value));

/**
 * The server names a holding only when it can verify the name. Otherwise it sends the identifier
 * back, which is shown as an identifier and never as a guess.
 */
export function naming(id: string, name: string) {
  const code = id.replace(/^ISIN:/, "");
  return name.includes(code) && name !== "Cash"
    ? { name: "Unidentified holding", code }
    : { name, code: null };
}

/** Today in India, as a date field wants it. */
export const today = () => dateField(Date.now());
const UNITS = [
  [10_000_000, "crore"],
  [100_000, "lakh"],
] as const;
/** “25 lakh” for 2500000, so nobody has to count zeros. Smaller amounts need no help. */
export const inWords = (value: string) => {
  const amount = Number(value);
  const [size, name] = UNITS.find(([size]) => amount >= size) ?? [];
  if (!size || !Number.isFinite(amount)) return "";
  const rounded = Number((amount / size).toFixed(2));
  const about = Math.round(rounded * size) === amount ? "" : "about ";
  return `${about}${rounded.toLocaleString("en-IN")} ${name}`;
};
