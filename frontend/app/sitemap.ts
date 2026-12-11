import type { MetadataRoute } from "next";
import snapshot from "@clubhub/snapshot";
import { venueSlug } from "./lib/utils";
import { VENUE_CLOSURES } from "./lib/closures";
import { venueSportPages } from "./lib/seo";
import { activityPages, areaPages, sportPages } from "./lib/searchPages";
import { CAMP_SEASONS } from "./lib/camps";
import { CITY } from "./lib/city";

const siteUrl = CITY.siteUrl;

export default function sitemap(): MetadataRoute.Sitemap {
  // Google recommends an accurate lastmod value, not the time the sitemap was requested.
  const snapshotModified = new Date(`${snapshot.generated_at}Z`);
  const eventRows = snapshot.events || [];
  const venueSet = new Set<string>();

  // Venues that only appear as a camp location (a school gym, a stable) or a
  // one-off community event spot (a cenotaph) have no schedule worth a page of
  // their own; camps are on /camps and events show on their dates.
  for (const event of eventRows) {
    if (event.venue_name && event.offering_type !== "camp" && event.offering_type !== "event") {
      venueSet.add(venueSlug(event.venue_name));
    }
  }

  for (const closure of VENUE_CLOSURES) {
    venueSet.add(venueSlug(closure.venueName));
  }

  const staticPages: MetadataRoute.Sitemap = [
    {
      url: siteUrl,
      lastModified: snapshotModified,
      changeFrequency: "daily",
      priority: 1,
    },
    {
      url: `${siteUrl}/sports`,
      lastModified: snapshotModified,
      changeFrequency: "daily",
      priority: 0.8,
    },
    {
      url: `${siteUrl}/venues`,
      lastModified: snapshotModified,
      changeFrequency: "daily",
      priority: 0.8,
    },
    ...(CITY.hasCamps
      ? [
          {
            url: `${siteUrl}/camps`,
            lastModified: snapshotModified,
            changeFrequency: "daily" as const,
            priority: 0.85,
          },
        ]
      : []),
  ];

  // Only sports with upcoming sessions; an empty sport page isn't worth indexing.
  const sportUrls = sportPages()
    .map(({ sport }) => sport)
    .sort()
    .map((sport) => ({
      url: `${siteUrl}/sports/${sport}`,
      lastModified: snapshotModified,
      changeFrequency: "daily" as const,
      priority: 0.7,
    }));

  const venuePages = Array.from(venueSet)
    .sort()
    .map((slug) => ({
      url: `${siteUrl}/venues/${slug}`,
      lastModified: snapshotModified,
      changeFrequency: "daily" as const,
      priority: 0.7,
    }));

  const venueSportUrls = venueSportPages()
    .sort((a, b) => `${a.venue}/${a.sport}`.localeCompare(`${b.venue}/${b.sport}`))
    .map(({ venue, sport }) => ({
      url: `${siteUrl}/venues/${venue}/${sport}`,
      lastModified: snapshotModified,
      changeFrequency: "daily" as const,
      priority: 0.6,
    }));

  const campUrls = (CITY.hasCamps ? CAMP_SEASONS : []).map(({ slug }) => ({
    url: `${siteUrl}/camps/${slug}`,
    lastModified: snapshotModified,
    changeFrequency: "daily" as const,
    priority: 0.8,
  }));

  const landingUrls = [
    ...areaPages().map(({ slug }) => `/areas/${slug}`),
    ...activityPages().map(({ sport, slug }) => `/sports/${sport}/${slug}`),
  ].map((path) => ({
    url: `${siteUrl}${path}`,
    lastModified: snapshotModified,
    changeFrequency: "daily" as const,
    priority: 0.8,
  }));

  return [...staticPages, ...campUrls, ...landingUrls, ...sportUrls, ...venuePages, ...venueSportUrls];
}

// Built once at deploy; required for the GitHub Pages static export.
export const dynamic = "force-static";
