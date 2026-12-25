const PATHS = {
  person: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM4 21c.6-4.2 3.8-6.5 8-6.5s7.4 2.3 8 6.5",
  shop: "M4 10v10h16V10M3 10l2-6h14l2 6a3 3 0 0 1-6 0 3 3 0 0 1-6 0 3 3 0 0 1-6 0ZM10 20v-5h4v5",
  office: "M3 9l9-6 9 6M5 9v9M10 9v9M14 9v9M19 9v9M3 21h18",
  shield: "M12 3l8 3v6c0 4.5-3.2 7.7-8 9-4.8-1.3-8-4.5-8-9V6ZM8.5 12l2.5 2.5 4.5-5",
  copy: "M8 8h12v12H8ZM16 8V4H4v12h4M12 12h4M12 16h4",
  megaphone: "M4 10v4h3l9 5V5L7 10ZM19 9.5c1 1.5 1 3.5 0 5M8 14l1.5 6H12l-1-4.5",
  truck: "M2 6h12v11H2ZM14 10h4l4 4v3h-8M6.5 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM17.5 20a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z",
  skip: "M5 5l9 7-9 7ZM18 5v14",
  ticket: "M3 7h18v3.5a1.5 1.5 0 0 0 0 3V17H3v-3.5a1.5 1.5 0 0 0 0-3ZM14 7v2M14 11v2M14 15v2",
  refund: "M4 9h11a5 5 0 0 1 0 10H8M8 5L4 9l4 4",
  key: "M8 16a4.5 4.5 0 1 0 0-9 4.5 4.5 0 0 0 0 9ZM12.5 11.5H22M18 11.5V16M22 11.5V15",
  swap: "M4 8h15M15 4l4 4-4 4M20 16H5M9 12l-4 4 4 4",
  pencil: "M4 20l1-5L16 4l4 4L9 19ZM13.5 6.5l4 4",
  bag: "M5 8h14l1 13H4ZM9 11V7a3 3 0 0 1 6 0v4",
  family: "M8 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM17 12a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5ZM2 20c.3-3.5 2.6-5.5 6-5.5s5.7 2 6 5.5M16 15c3 0 5 1.6 5.5 4.5",
  crowd: "M12 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM5 13a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5ZM19 13a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5ZM6.5 20c.3-4 2.3-6.5 5.5-6.5s5.2 2.5 5.5 6.5M1.5 19c.2-2 1.2-3.2 3-3.5M22.5 19c-.2-2-1.2-3.2-3-3.5",
  alert: "M12 3l10 18H2ZM12 10v5M12 17.5v.5",
  check: "M4 12.5l5.5 5.5L20 6.5",
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name, size = 24 }: { name: IconName; size?: number }) {
  return (
    <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  );
}
