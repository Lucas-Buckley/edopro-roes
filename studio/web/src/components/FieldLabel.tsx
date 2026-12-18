import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
} from "react";
import { createPortal } from "react-dom";
import { HelpCircle } from "lucide-react";

interface FieldLabelProps {
  htmlFor?: string;
  label: string;
  optional?: boolean;
  tooltip?: string;
  className?: string;
}

interface PopoverCoords {
  top: number;
  left: number;
  placement: "top" | "bottom";
}

/**
 * Form label displaying explicit optionality and an interactive `?` help popover.
 * Hovering or holding left mouse reveals the explanation; left-clicking pins it
 * open until the user left-clicks elsewhere or presses Escape.
 */
export function FieldLabel({
  htmlFor,
  label,
  optional = false,
  tooltip,
  className = "field-label",
}: FieldLabelProps) {
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const [hovered, setHovered] = useState(false);
  const [held, setHeld] = useState(false);
  const [pinned, setPinned] = useState(false);
  const [coords, setCoords] = useState<PopoverCoords | null>(null);

  const isOpen = Boolean(tooltip) && (hovered || held || pinned);

  const updatePosition = useCallback(() => {
    const trigger = triggerRef.current;
    if (!trigger) return;
    const rect = trigger.getBoundingClientRect();
    const popRect = popoverRef.current?.getBoundingClientRect();
    const popWidth = popRect?.width ?? 260;
    const popHeight = popRect?.height ?? 64;
    const margin = 8;
    const gap = 8;

    const spaceBelow = window.innerHeight - rect.bottom - margin;
    const placement: "top" | "bottom" =
      spaceBelow >= popHeight + gap || rect.top - margin < popHeight + gap ? "bottom" : "top";
    const rawTop = placement === "bottom" ? rect.bottom + gap : rect.top - popHeight - gap;
    const maxTop = Math.max(margin, window.innerHeight - popHeight - margin);
    const top = Math.min(Math.max(margin, rawTop), maxTop);

    const centeredLeft = rect.left + rect.width / 2 - popWidth / 2;
    const maxLeft = Math.max(margin, window.innerWidth - popWidth - margin);
    const left = Math.min(Math.max(margin, centeredLeft), maxLeft);

    setCoords({ top, left, placement });
  }, []);

  useLayoutEffect(() => {
    if (!isOpen) {
      setCoords(null);
      return;
    }
    updatePosition();
  }, [isOpen, tooltip, updatePosition]);

  useEffect(() => {
    if (!isOpen) return;
    const handleReposition = () => updatePosition();
    window.addEventListener("scroll", handleReposition, true);
    window.addEventListener("resize", handleReposition);
    return () => {
      window.removeEventListener("scroll", handleReposition, true);
      window.removeEventListener("resize", handleReposition);
    };
  }, [isOpen, updatePosition]);

  useEffect(() => {
    if (!held) return;
    const handleMouseUp = (e: MouseEvent) => {
      if (e.button === 0) {
        setHeld(false);
      }
    };
    window.addEventListener("mouseup", handleMouseUp);
    return () => window.removeEventListener("mouseup", handleMouseUp);
  }, [held]);

  useEffect(() => {
    if (!pinned) return;
    const handleOutsideMouseDown = (e: MouseEvent) => {
      if (e.button !== 0) return;
      const target = e.target as Node | null;
      if (
        (target && triggerRef.current?.contains(target)) ||
        (target && popoverRef.current?.contains(target))
      ) {
        return;
      }
      setPinned(false);
      setHovered(false);
    };
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setPinned(false);
        setHovered(false);
      }
    };
    document.addEventListener("mousedown", handleOutsideMouseDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleOutsideMouseDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [pinned]);

  const handleMouseDown = (e: ReactMouseEvent<HTMLButtonElement>) => {
    if (e.button === 0) {
      setHeld(true);
    }
  };

  const handleClick = (e: ReactMouseEvent<HTMLButtonElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setPinned((prev) => !prev);
  };

  return (
    <label
      className={className}
      htmlFor={htmlFor}
      style={{ display: "inline-flex", alignItems: "center", gap: 5, flexWrap: "wrap" }}
    >
      <span>{label}</span>
      {optional ? <span className="field-optional-tag">(optional)</span> : null}
      {tooltip ? (
        <button
          ref={triggerRef}
          type="button"
          className={`field-help-icon${isOpen ? " is-open" : ""}`}
          aria-label={`${label} help`}
          aria-expanded={isOpen}
          onMouseEnter={() => setHovered(true)}
          onMouseLeave={() => setHovered(false)}
          onMouseDown={handleMouseDown}
          onClick={handleClick}
        >
          <HelpCircle size={12} />
        </button>
      ) : null}
      {isOpen && tooltip && typeof document !== "undefined"
        ? createPortal(
            <div
              ref={popoverRef}
              role="tooltip"
              className={`field-help-popover field-help-popover--${coords?.placement ?? "bottom"}`}
              style={
                coords
                  ? { top: coords.top, left: coords.left }
                  : { top: -9999, left: -9999, visibility: "hidden" }
              }
            >
              {tooltip}
            </div>,
            document.body,
          )
        : null}
    </label>
  );
}
