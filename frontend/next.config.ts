import type { NextConfig } from "next";

// Static export (D11): `next build` writes plain files to out/, which the Nginx gateway
// serves. No Node process runs in the stack.
const config: NextConfig = {
  output: "export",
  reactStrictMode: true,
  // No image optimisation server exists in a static export
  images: { unoptimized: true },
  poweredByHeader: false,
};

export default config;
