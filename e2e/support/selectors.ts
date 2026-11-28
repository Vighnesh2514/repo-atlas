function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export const navigation = {
  dashboard: "Dashboard",
  repositories: "Repositories",
  changes: "Git Changes",
  explorer: "Code Explorer",
  architecture: "Architecture Map",
  impact: "Impact Analysis",
  assistant: "AI Assistant",
  settings: "Settings",
} as const;

export const repositorySelectors = {
  pathInput: /local repository path/i,
  importButton: /import repository/i,
  confirmButton: "Confirm",
  statusReady: "Ready",
  statusNotScanned: "Not scanned",
  statusScanning: "Scanning",
  removeButton: (name: string) => new RegExp(`remove ${escapeRegExp(name)}`, "i"),
  readiness: {
    unscanned: /has not been indexed yet/i,
    unsupportedFile: /not parsed into symbols or dependencies/i,
  },
} as const;

export const explorerSelectors = {
  filesTab: "Files",
  symbolsTab: "Symbols",
  fileSearch: /search repository files/i,
} as const;

export const architectureSelectors = {
  languageFilter: "Language filter",
  searchNodes: /search graph nodes/i,
  heading: "Graph statistics",
} as const;

export const impactSelectors = {
  repository: "Impact repository",
  fileSearch: /search impact file/i,
  analyzeFile: "Analyze file impact",
  analyzeSymbol: "Analyze symbol impact",
  summary: "Impact summary",
  directDependents: "Direct dependents",
} as const;

export const changesSelectors = {
  repository: "Git repository",
  refresh: "Refresh",
  scopes: {
    all: "All",
    staged: "Staged",
    unstaged: "Unstaged",
    untracked: "Untracked",
  },
  commitsHeading: "Recent commits",
} as const;

export const reviewSelectors = {
  heading: "AI code review",
  start: "Review changes",
  dialogName: "Review AI review request",
  consentAndReview: /consent and review|send review/i,
  sendReview: "Send review",
  insufficient: "The provider returned insufficient or malformed review output.",
  staleImpact: /Git changes were refreshed after this impact analysis/,
  staleReview: /Git changes were refreshed after this review/,
} as const;

export const assistantSelectors = {
  question: /question for the repository/i,
  review: "Review",
  dialogName: "Review AI request",
  consentAndSend: /consent and send|send question/i,
  insufficient: /does not support a reliable answer/i,
} as const;

export const settingsSelectors = {
  connected: "Connected",
  unavailable: "Unavailable",
  aiProvider: "AI provider",
  indexing: "Repository indexing",
  privacy: "Privacy & security",
  limitations: "Current limitations",
} as const;
