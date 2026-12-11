/** Every string of the chart assistant. Plain words: no advice, no promises. */

export const COPY = {
  title: "Assistant",
  intro:
    "Ask about the chart you have open. The assistant can switch indicators, panels and the forecast overlay, and draw levels, lines, zones and marks. Everything it does is listed here and can be undone.",
  placeholder: "For example: Add RSI and mark the key levels",
  examplesTitle: "Try",
  examples: [
    "Mark the key support and resistance levels",
    "Add RSI and Bollinger bands",
    "Explain what the volume is doing",
    "Clean up the chart",
  ],
  hint: "Enter to send, Shift+Enter for a new line",
  send: "Send",
  sending: "Working",
  working: ["Reading the chart", "Checking stored data", "Preparing changes"],
  newChat: "New chat",
  assistantName: "Assistant",
  quickTitle: "Follow-ups",
  quick: ["Explain what you did", "Add a level I missed", "Clean up the chart"],
  pinned: "Pinned:",
  pinClear: "Remove the pin",
  you: "You",
  confirmTitle: "Review before anything is sent",
  confirmBody:
    "The assistant sends your question, which chart is open, what is switched on, the names of its drawings, and compact summaries of stored data. Enabled MCP tools receive only their approved public market fields. Their evidence may be sent to the AI model. Raw bars and files stay on this Mac.",
  payload: "What would be sent",
  confirm: "Send and start",
  cancel: "Cancel",
  done: "Done",
  undo: "Undo",
  undone: "Undone",
  revertAll: "Undo all",
  rejectedTitle: "Not done",
  evidence: "Evidence",
  forecastTitle: "Run a forecast?",
  forecastBody:
    "This uses a forecasting model on your stored bars and may take a while.",
  forecastRun: "Run forecast",
  forecastStarted:
    "The forecast was started. It shows on the chart when it finishes.",
  drawingsTitle: "AI drawings on this chart",
  noDrawings: "None yet",
  delete: "Delete",
  aiDrawn: "AI-drawn",
  clearDrawings: "Delete all",
  fellBack: "ChatGPT was not used, so the API key was used.",
  blocked: {
    "llm.offline": "AI is off while Quantora is offline.",
    "llm.needs_hybrid": "AI needs the Hybrid network mode.",
    "llm.no_credentials": "No sign-in or key is saved for AI.",
    "llm.model_unknown":
      "No model is chosen yet. Choose one in Settings, under AI.",
  } as Record<string, string>,
  noAsset: "Open an asset with stored bars to use the assistant.",
} as const;
