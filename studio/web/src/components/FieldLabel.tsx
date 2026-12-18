import { HelpCircle } from "lucide-react";

interface FieldLabelProps {
  htmlFor?: string;
  label: string;
  optional?: boolean;
  tooltip?: string;
  className?: string;
}

/**
 * Form label displaying explicit optionality and hover explanation tooltip.
 */
export function FieldLabel({
  htmlFor,
  label,
  optional = false,
  tooltip,
  className = "field-label",
}: FieldLabelProps) {
  return (
    <label
      className={className}
      htmlFor={htmlFor}
      title={tooltip}
      style={{ display: "inline-flex", alignItems: "center", gap: 5, flexWrap: "wrap" }}
    >
      <span>{label}</span>
      {optional ? <span className="field-optional-tag">(optional)</span> : null}
      {tooltip ? (
        <span
          className="field-help-icon"
          title={tooltip}
          aria-label={`${label} help: ${tooltip}`}
        >
          <HelpCircle size={12} />
        </span>
      ) : null}
    </label>
  );
}
