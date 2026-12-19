// The commands the dashboard tells people to type. They live here, not in the message
// catalogs, because they are the same in every language; dashboard.test.tsx checks the
// install lines against this repository's plugin marketplace.

/** Typed in Claude Code: this repository's marketplace, then the plugin that runs the MCP server. */
export const INSTALL_COMMANDS = [
  "/plugin marketplace add SunflowersLwtech/covate",
  "/plugin install covate-mcp@covate",
] as const;

/**
 * Run in a terminal, in the project the quiz was about. uvx runs the latest Covate from
 * GitHub, so it works whichever way Covate was installed (plugin, installer, Docker).
 */
export const SYNC_COMMAND = "uvx --from git+https://github.com/SunflowersLwtech/covate covate sync";
