import React from "react";
const icons: Record<string, string> = {
  home: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  globe:
    "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M3 12h18 M12 3C6 8 6 16 12 21 18 16 18 8 12 3",
  monitor: "M2 13h5l3-9 4 16 3-10 2 3h3",
  shield: "M12 2 4 5v6q0 7 8 11 8-4 8-11V5z M8.5 11.5l2.5 2.5 5-5",
  users:
    "M15 21v-2a5 5 0 0 0-5-5H7a5 5 0 0 0-5 5v2 M12.5 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M17 4q6 3 0 7 M17 14q5 0 5 7",
  box: "M12 2 3 7v10l9 5 9-5V7z M3 7l9 5 9-5 M12 12v10 M7.5 4.5l9 5",
  mail: "M3 4h18v16H3z M3 6l9 7 9-7",
  file: "M2 6q0-2 2-2h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2z M2 10h20",
  database:
    "M3 6a9 3.5 0 1 0 18 0 9 3.5 0 1 0-18 0 M3 6v12a9 3.5 0 0 0 18 0V6 M3 12a9 3.5 0 0 0 18 0",
  backup:
    "M6 18a5 5 0 0 1-1-9 7 7 0 0 1 14-1 5 5 0 0 1-1 10 M12 12v10 M8 16l4-4 4 4",
  dns: "M8 3h8v5H8z M12 8v5 M5 16v-3h14v3 M2 16h6v5H2z M16 16h6v5h-6z",
  code: "M8 6 2 12l6 6 M16 6l6 6-6 6 M14 3l-4 18",
  arrow: "M5 12h14 M14 7l5 5-5 5",
  chev: "M9 6l6 6-6 6",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M15 15l6 6",
  menu: "M3 4h18v16H3z M9 4v16",
  moon: "M20.5 14A9 9 0 0 1 10 3a9 9 0 1 0 10.5 11z",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0 M12 2v2 M12 20v2 M2 12h2 M20 12h2 M5 5l1.5 1.5 M17.5 17.5 19 19 M5 19l1.5-1.5 M17.5 6.5 19 5",
  x: "M6 6l12 12 M6 18 18 6",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 6v6l4 2",
  user: "M20 21a8 8 0 0 0-16 0 M12 13a5 5 0 1 0 0-10 5 5 0 0 0 0 10",
  lock: "M6 10h12v11H6z M8 10V7a4 4 0 0 1 8 0v3",
  plus: "M12 5v14 M5 12h14",
  layout: "M3 4h18v16H3z M3 9h18 M9 9v11",
  panel: "M3 4h18v16H3z M3 9h18 M9 9v11 M12.5 13h5 M12.5 16h3",
  server: "M4 4h16v6H4z M4 14h16v6H4z M7 7h.2 M7 17h.2 M11 7h6 M11 17h6",
  logout: "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4 M16 17l5-5-5-5 M21 12H9",
  eye: "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12 M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
  eyeoff: "M3 3l18 18 M10.5 5.2A10.4 10.4 0 0 1 12 5c6 0 10 7 10 7a17.7 17.7 0 0 1-3.2 4.1 M6.6 6.7C3.7 8.5 2 12 2 12s4 7 10 7c1.6 0 3-.4 4.3-1 M9.9 9.9A3 3 0 0 0 14.1 14.1",
  check: "M5 12l5 5L20 7",
  key: "M10.5 13.5a4 4 0 1 1-5.7 5.7 4 4 0 0 1 5.7-5.7 M11.9 11.9L21 2.8 M17.5 6.4l2.1 2.1 M14.5 9.4l2.1 2.1",
  settings: "M4 6h16 M4 12h16 M4 18h16 M8 4v4 M16 10v4 M10 16v4",
  login: "M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4 M10 17l5-5-5-5 M15 12H3",
  folder: "M3 6.5A1.5 1.5 0 0 1 4.5 5h4.6l2 2h8.4A1.5 1.5 0 0 1 21 8.5v9A1.5 1.5 0 0 1 19.5 19h-15A1.5 1.5 0 0 1 3 17.5z",
  upload: "M12 16V4 M7 9l5-5 5 5 M4 20h16",
  download: "M12 4v12 M7 11l5 5 5-5 M4 20h16",
  trash: "M4 7h16 M9 7V4h6v3 M6 7l1 13h10l1-13 M10 11v6 M14 11v6",
  refresh: "M20 11a8 8 0 1 0-2.3 5.7 M20 4v7h-7",
  archive: "M3 4h18v4H3z M5 8v12h14V8 M10 12h4",
  copy: "M8 8h12v12H8z M4 16V4h12",
  move: "M5 19L19 5 M9 5h10v10",
  edit: "M4 20h4l10-10-4-4L4 16z M13 6l4 4",
  external: "M14 3h7v7 M10 14L21 3 M21 14v7H3V3h7",
  brand:
    "M12 3a9 9 0 1 0 0 18q3 0 2-3t3-3q5 0 4-5a9 9 0 0 0-9-7 M7 11h.2 M10 7h.2 M15 7h.2 M17 11h.2",
  github:
    "M12 .5C5.65.5.5 5.65.5 12c0 5.08 3.29 9.39 7.86 10.91.58.1.79-.25.79-.56 0-.28-.01-1.02-.02-2-3.2.7-3.88-1.54-3.88-1.54-.52-1.33-1.28-1.68-1.28-1.68-1.05-.72.08-.7.08-.7 1.16.08 1.77 1.19 1.77 1.19 1.03 1.77 2.7 1.26 3.36.96.1-.75.4-1.26.73-1.55-2.55-.29-5.23-1.28-5.23-5.7 0-1.26.45-2.29 1.19-3.1-.12-.29-.52-1.46.11-3.05 0 0 .97-.31 3.18 1.18a11.1 11.1 0 0 1 5.8 0c2.21-1.49 3.18-1.18 3.18-1.18.63 1.59.23 2.76.11 3.05.74.81 1.19 1.84 1.19 3.1 0 4.43-2.69 5.4-5.25 5.69.41.35.78 1.05.78 2.12 0 1.53-.01 2.76-.01 3.14 0 .31.21.67.8.55A11.51 11.51 0 0 0 23.5 12C23.5 5.65 18.35.5 12 .5z",
};

export function Icon({ name }: { name: string }) {
  const solid = name === "github";
  return (
    <svg
      aria-hidden="true"
      width="20"
      height="20"
      viewBox="0 0 24 24"
      fill={solid ? "currentColor" : "none"}
      stroke={solid ? "none" : "currentColor"}
      strokeWidth={solid ? "0" : "1.8"}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={icons[name]} />
    </svg>
  );
}
export function Logo({ compact = false }: { compact?: boolean } = {}) {
  const id = React.useId().replace(/:/g, "");
  return (
    <div className={compact ? ["logo", "logo-mark"].join(" ") : "logo"}>
      <svg aria-hidden="true" viewBox="0 0 40 40" width="36" height="36">
        <defs>
          <linearGradient id={id} x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="#3f6df2" />
            <stop offset="1" stopColor="#1f3fae" />
          </linearGradient>
        </defs>
        <rect x="1" y="1" width="38" height="38" rx="11" fill={"url(#" + id + ")"} />
        <path d="M13 11v18 M27 11v18 M13 20h14" stroke="#fff" strokeWidth="4.2" strokeLinecap="round" fill="none" />
        <path d="M13 20h14" stroke="#9cf2df" strokeWidth="4.2" strokeLinecap="round" fill="none" />
      </svg>
      {!compact && <span>HeraPanel</span>}
    </div>
  );
}
