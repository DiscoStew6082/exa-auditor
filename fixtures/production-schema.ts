// Reduced, adapted reproduction of observed production drift: the deprecated
// parameters exactly as they appeared in a real production tool schema found
// by a 2026 audit, with their deprecation-era descriptions preserved. This is
// not a complete copy of that schema. Lines with "// expect: <rule-id>" must
// be flagged; lines without must not be. highlightsNumSentences is
// intentionally present WITHOUT a marker: it is the same deprecated
// parameter flattened into camelCase, which string-boundary matching
// deliberately does not flag (documented limitation).
declare const Type: { Optional: <T>(v: T) => T; String: (o?: unknown, d?: unknown) => string; Number: (o?: unknown, d?: unknown) => number; Array: <T>(v: T, o?: unknown) => T[] };
const startCrawlDate = Type.Optional( // expect: crawl-date-filters
  Type.String({
    description: "Only include results crawled after this date (ISO 8601: YYYY-MM-DD)",
  }),
);
const endCrawlDate = Type.Optional( // expect: crawl-date-filters
  Type.String({
    description: "Only include results crawled before this date (ISO 8601: YYYY-MM-DD)",
  }),
);
const includeText = Type.Optional( // expect: include-exclude-text
  Type.Array(Type.String(), {
    description: "Only include results containing ALL of these text strings",
  }),
);
const excludeText = Type.Optional( // expect: include-exclude-text
  Type.Array(Type.String(), {
    description: "Exclude results containing ANY of these text strings",
  }),
);
const highlightsNumSentences = Type.Optional(
  Type.Number({
    description: "Deprecated: mapped to ~1333 chars/sentence.",
  }),
);
const highlightsPerUrl = Type.Optional( // expect: highlights-per-url
  Type.Number({
    description: "Deprecated: currently ignored server-side.",
  }),
);
const subpageTarget = Type.Optional( // expect: contents-subpages-on-search
  Type.Array(Type.String(), {
    description: "Keywords to target when selecting subpages",
  }),
);
// Negative controls: updated equivalents must not be flagged.
const startPublishedDate = Type.Optional(Type.String({}));
const highlightsMaxCharacters = Type.Optional(Type.Number({}));