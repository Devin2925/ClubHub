import type { Metadata } from "next";
import { CITY } from "../lib/city";
import { DEMO_MODE } from "../lib/demo";
import { getDemoSports } from "../lib/snapshot.server";
import SportsPageClient from "./SportsPageClient";

export const revalidate = 3600;

// Without its own metadata this page inherited the homepage's title, description and
// canonical, so Google read /sports as a duplicate of / and dropped it.
export const metadata: Metadata = {
  title: `${CITY.name} Drop-In Sports and Activities`,
  description: `Browse drop-in sports, swims, skates and fitness classes by activity across ${CITY.place} and ${CITY.region}, with today's times at every rec centre.`,
  alternates: {
    canonical: "/sports",
  },
  openGraph: {
    title: `${CITY.name} Drop-In Sports and Activities | ${CITY.siteName}`,
    description: `Browse drop-in sports, swims, skates and fitness classes by activity across ${CITY.region}.`,
    url: "/sports",
    type: "website",
  },
};

export default function SportsPage() {
  return <SportsPageClient demoSports={DEMO_MODE ? getDemoSports() : null} />;
}
