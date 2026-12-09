/** Every string on the Research screen. Plain words; no advice, no promises. */

export const COPY = {
  title: "Research",
  intro:
    "Ask a question about an asset in your library. Quantora collects evidence from your stored data and writes a cited report.",
  placeholder: "For example: Is volume confirming the trend in BTCUSDT?",
  ask: "Ask",
  asking: "Working",
  newSession: "New conversation",
  history: "Conversations",
  searchHistory: "Search conversations",
  noHistory: "No conversations yet",
  clear: "Clear history",
  clearTitle: "Clear all research history?",
  clearBody:
    "Quantora deletes every conversation, report and its evidence from this Mac. This cannot be undone.",
  clearConfirm: "Clear history",
  steps: {
    plan: "Plan",
    analysis: "Analysis",
    forecast: "Forecasts",
    validate: "Checks",
    report: "Report",
  },
  confirmTitle: "Review before anything is sent",
  confirmBody:
    "A language model may be used to plan and to write this report. Only the text below and compact summaries of the evidence are sent, never your bars or files.",
  payload: "What would be sent",
  steps2: "Planned steps",
  skipped: "Skipped or reduced",
  estCost: "Estimated cost, at most",
  estPeak: "Peak memory for models",
  confirm: "Send and run",
  cancel: "Cancel",
  localOnly: "Run locally, no AI",
  runningLocal: "Running with local analysis only.",
  blocked: {
    "llm.offline":
      "AI is off while Quantora is offline. Reports use local analysis only.",
    "llm.needs_hybrid":
      "AI needs the Hybrid network mode. Reports use local analysis only.",
    "llm.no_credentials":
      "No OpenAI key is saved. Reports use local analysis only.",
    "llm.model_unknown":
      "No model is chosen yet. Reports use local analysis only.",
  } as Record<string, string>,
  fact: "Fact",
  interpretation: "Interpretation",
  evidence: "Evidence",
  evidenceNone: "No evidence was collected.",
  asOf: "As of",
  source: "Source",
  flags: "Quality flags",
  openChart: "Open the chart",
  close: "Close",
  concerns: "Checks and limits",
  footer: "Models and settings used",
  exportMd: "Copy as Markdown",
  copied: "Copied",
  failed: "This run did not finish.",
  cancelled: "This run was cancelled.",
  notAvailable: "Not available until a later phase.",
  cost: "Cost",
  free: "No cost",
  loading: "Loading",
} as const;
