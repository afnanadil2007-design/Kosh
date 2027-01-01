import { naming } from "./format";

export function HoldingName({ id, name }: { id: string; name: string }) {
  const known = naming(id, name);
  return (
    <span className="holding-name">
      <span>{known.name}</span>
      {known.code && <small title="No verified name">{known.code}</small>}
    </span>
  );
}
