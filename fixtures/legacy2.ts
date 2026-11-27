// Realistic legacy Exa client code (2024-era patterns) for linter testing.
// Lines with "// expect: <rule-id>" must be flagged; lines without must not be.
const API = "https://api.exa.ai";
declare const init: RequestInit;
declare function post(url: string, body: unknown): Promise<Response>;
declare const body: Record<string, unknown>;

export async function findSimilarDocs(url: string) {
  const res = await fetch(`${API}/findSimilar`, init); // expect: findsimilar-endpoint
  return post("https://api.exa.ai/context", body); // expect: context-endpoint
}

export function buildLegacyPayload(opts: unknown) {
  const payload: any = {
    useAutoprompt: true, // expect: use-autoprompt
    category: "tweet", // expect: category-tweet
    startCrawlDate: "2025-06-01", // expect: crawl-date-filters
    endCrawlDate: "2025-12-31", // expect: crawl-date-filters
    crawledBeforeDate: "2025-12-31", // expect: crawled-before-date
    includeText: ["exact phrase"], // expect: include-exclude-text
    excludeText: ["sponsored"], // expect: include-exclude-text
    contents: {
      livecrawl: "always", // expect: contents-livecrawl
      highlights: { numSentences: 3 }, // expect: highlights-num-sentences
    },
  };
  payload.contents.context = true; // expect: contents-context
  payload.contents.livecrawl = "never"; // expect: contents-livecrawl
  payload.contents.subpages = 3; // expect: contents-subpages-on-search
  body.subpageTarget = ["docs"]; // expect: contents-subpages-on-search
  const single = { category: 'tweet' }; // expect: category-tweet
  return payload;
}

export function readLegacyResponse(data: any, page: any) {
  if (data.resolvedSearchType === "neural") { // expect: resolved-search-type
    const legacyScores = page.highlightScores ?? []; // expect: highlight-scores
  }
  // migration note: results[].score is gone for type auto // expect: auto-score
  const opts = { highlightsPerUrl: 4 }; // expect: highlights-per-url
  return opts;
}

// Negative cases: none of these may be flagged.
const livecrawlEnabled = false;
const useAutopromptFallback = true;
const contextEndpoint = "/ctx";
const subpagesCount = 3;