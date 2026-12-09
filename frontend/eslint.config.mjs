import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const config = [
  ...nextVitals,
  ...nextTs,
  { ignores: [".next/**", "out/**", "node_modules/**", "lib/api-schema.d.ts", "next-env.d.ts"] },
  {
    rules: {
      // Logging belongs to the services; the browser console is not a log store
      "no-console": "error",
      "@typescript-eslint/no-explicit-any": "error",
    },
  },
];

export default config;
