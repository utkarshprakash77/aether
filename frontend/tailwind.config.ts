import type { Config } from "tailwindcss";
export default { content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"], theme: { extend: { colors: { ink: { 950: "#0a0f1c", 900: "#0e1526", 800: "#141d33", 700: "#1c2745" }, accent: "#5eead4", warn: "#fbbf24", danger: "#f87171", ok: "#4ade80" }, fontFamily: { sans: ["Inter", "ui-sans-serif", "system-ui"] } } }, plugins: [] } satisfies Config;
