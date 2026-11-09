import { cn } from "@/lib/utils/cn";

/** Decorative node graph. CSS-only, no images, no network requests. */
export function AtlasIllustration({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 260 120"
      className={cn("h-24 w-auto", className)}
      fill="none"
      aria-hidden="true"
      focusable="false"
    >
      <g stroke="#7c9cff" strokeOpacity="0.26" strokeWidth="1">
        <path d="M46 60 92 34M46 60l46 26M92 34l46-4M92 34l46 30M92 86l46-26M92 86l46 22M138 30l46 28M138 64l46-6M138 108l46-44M184 58l30 22M184 58l32-18" />
      </g>
      <circle
        cx="138"
        cy="64"
        r="11"
        fill="#7c9cff"
        fillOpacity="0.09"
        className="animate-[atlas-pulse_5s_ease-in-out_infinite] motion-reduce:animate-none"
      />
      <g fill="#0f1319" stroke="#7c9cff" strokeWidth="1.4">
        <circle cx="46" cy="60" r="5" />
        <circle cx="92" cy="34" r="4" />
        <circle cx="92" cy="86" r="4" />
        <circle cx="138" cy="30" r="3.5" />
        <circle cx="138" cy="64" r="6" />
        <circle cx="138" cy="108" r="3.5" />
        <circle cx="184" cy="58" r="4" />
        <circle cx="216" cy="80" r="3" />
        <circle cx="216" cy="40" r="3" />
      </g>
    </svg>
  );
}
