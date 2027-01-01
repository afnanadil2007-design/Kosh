export type Part = {
  id: string;
  label: string;
  /** Drawing size only. Shown figures always come from the server. */
  size: number;
  colour: string;
};

/** Parts of one total on a shared scale. The list beside it carries names and figures. */
export function Strip({
  parts,
  scale,
  selected,
  onSelect,
}: {
  parts: Part[];
  scale: number;
  selected?: string | null;
  onSelect?: (id: string) => void;
}) {
  return (
    <div className="strip" aria-hidden="true">
      {parts
        .filter((part) => part.size > 0)
        .map((part) => (
          <span
            key={part.id}
            title={part.label}
            data-dim={!!selected && selected !== part.id}
            data-pick={!!onSelect}
            style={{
              width: `${(part.size / (scale || 1)) * 100}%`,
              background: part.colour,
            }}
            onClick={onSelect && (() => onSelect(part.id))}
          />
        ))}
    </div>
  );
}
