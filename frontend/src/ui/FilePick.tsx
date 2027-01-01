import { useId, useState } from "react";
import { FileCheck2, Upload } from "lucide-react";

/**
 * One file, chosen with a click, from the keyboard or by dropping it on the box. The browser's
 * own file input covers the box, so all three are its normal behaviour.
 */
export function FilePick({
  label,
  hint,
  accept,
  chosen,
  onPick,
}: {
  label: string;
  hint: string;
  accept: string;
  /** The name of the file in use, once there is one. */
  chosen?: string | null;
  onPick: (file: File) => void;
}) {
  const id = useId();
  const [over, setOver] = useState(false);
  const Icon = chosen ? FileCheck2 : Upload;
  return (
    <div
      className="file-pick"
      data-over={over}
      onDragEnter={() => setOver(true)}
      onDragLeave={() => setOver(false)}
      onDrop={() => setOver(false)}
    >
      <Icon size={20} aria-hidden="true" />
      <div>
        <strong>{chosen ?? label}</strong>
        <small id={id}>{chosen ? "Choose or drop another file" : hint}</small>
      </div>
      <input
        type="file"
        accept={accept}
        aria-label={label}
        aria-describedby={id}
        onChange={(event) => {
          const file = event.target.files?.[0];
          // Cleared so that picking the same file again, after correcting it, is noticed.
          event.target.value = "";
          if (file) onPick(file);
        }}
      />
    </div>
  );
}
