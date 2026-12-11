import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // The shared UI package is consumed from TypeScript source.
  transpilePackages: ["@interview/ui"],
  reactStrictMode: true,
  poweredByHeader: false,
};

export default nextConfig;
