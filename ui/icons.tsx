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
  brand:
    "M12 3a9 9 0 1 0 0 18q3 0 2-3t3-3q5 0 4-5a9 9 0 0 0-9-7 M7 11h.2 M10 7h.2 M15 7h.2 M17 11h.2",
};

export function Icon({ name }: { name: string }) {
  return (
    <svg
      aria-hidden="true"
      width="20"
      height="20"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={icons[name]} />
    </svg>
  );
}
export function Logo() {
  return (
    <div className="logo">
      <svg aria-hidden="true" viewBox="0 0 38 38" width="34" height="34">
        <rect width="38" height="38" rx="10" fill="#315bdb" />
        <path
          d="M9 10l6-3v10l8-4v-3l6-3v21l-6 3V20l-8 4v4l-6 3z"
          fill="white"
        />
        <path d="M15 17l8-4v7l-8 4z" fill="#9cf2df" />
      </svg>
      <span>HeraPanel</span>
    </div>
  );
}
