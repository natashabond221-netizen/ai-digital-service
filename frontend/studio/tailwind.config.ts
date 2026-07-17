import type { Config } from "tailwindcss";
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        violet: { DEFAULT: "#7c3aed", 2: "#8b5cf6" },
        blueAccent: "#60a5fa",
        bg: { 0: "#0b0518", 1: "#1a0b2e", 2: "#2d1b4e" },
        card: "#15102a",
        ink: "#f5f3ff",
        muted: "#b8add6",
      },
      fontFamily: { sans: ["Manrope", "system-ui", "sans-serif"], display: ["Space Grotesk", "sans-serif"] },
      borderRadius: { card: "22px" },
    },
  },
  plugins: [],
} satisfies Config;
