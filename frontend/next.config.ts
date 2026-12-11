import type { NextConfig } from "next";

// One app, two sites: NEXT_PUBLIC_CITY picks the city (app/lib/city.ts) and its data
// snapshot. Victoria is the default, so an unset variable builds clubhubvictoria.ca.
const city = process.env.NEXT_PUBLIC_CITY === "vancouver" ? "vancouver" : "victoria";
const snapshotFile = city === "vancouver" ? "./data/vancouver-snapshot.json" : "./data/demo-snapshot.json";
const canonicalHost = city === "vancouver" ? "clubhubvancouver.ca" : "clubhubvictoria.ca";
// STATIC_EXPORT=1 (set by .github/workflows/pages.yml) writes plain files to out/ for GitHub
// Pages. A static export can't run redirects, so there GitHub Pages itself sends www to the
// apex. Builds without it (Vercel, local checks) keep the redirect below.
const staticExport = process.env.STATIC_EXPORT === "1";

const nextConfig: NextConfig = {
  turbopack: {
    resolveAlias: {
      "@clubhub/snapshot": snapshotFile,
    },
  },
  ...(staticExport
    ? { output: "export" as const }
    : {
        async redirects() {
          return [
            {
              source: "/:path*",
              has: [{ type: "host" as const, value: `www.${canonicalHost}` }],
              destination: `https://${canonicalHost}/:path*`,
              permanent: true,
            },
          ];
        },
      }),
};

export default nextConfig;
