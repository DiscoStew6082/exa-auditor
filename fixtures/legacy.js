fetch("https://api.exa.ai/findSimilar"); // expect: findsimilar-endpoint
fetch("https://api.exa.ai/context"); // expect: context-endpoint
const autoprompt = { useAutoprompt: true }; // expect: use-autoprompt
const exact = { includeText: ["Paris"] }; // expect: include-exclude-text
const oldContext = "contents.context"; // expect: contents-context
const crawl = { livecrawl: "always" }; // expect: contents-livecrawl
const subpages = { subpageTarget: "documentation" }; // expect: contents-subpages-on-search
const snapshot = { crawledBeforeDate: "2026-01-01" }; // expect: crawled-before-date
const sentences = { numSentences: 2 }; // expect: highlights-num-sentences
const perUrl = { highlightsPerUrl: 2 }; // expect: highlights-per-url
const dates = { startCrawlDate: "2026-01-01" }; // expect: crawl-date-filters
const resolved = response.resolvedSearchType; // expect: resolved-search-type
const scores = result.highlightScores; // expect: highlight-scores
const scorePath = "results[].score"; // expect: auto-score
const removed = { category: "tweet" }; // expect: category-tweet
