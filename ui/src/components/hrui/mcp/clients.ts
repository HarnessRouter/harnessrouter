// The MCP page's facts, apart from its drawing (mcp/McpPage): the address an MCP client is given, and what each client
// is told to run or paste.

/** The name a client lists this instance under. */
export const SERVER = 'harnessrouter';
/** Codex reads the key from the environment, from this variable. */
export const KEY_ENV = 'HARNESSROUTER_API_KEY';
/** What a command or config says where the person's key goes, until a key is made on the page. */
export const KEY_HOLE = '<your key>';

/** `cursor`: the app is now called Grok Build. Both names are given, since a copy not updated yet is still Cursor;
 *  the two read the same file. */
export type Client = 'claude-code' | 'codex' | 'cursor' | 'other';
export const CLIENTS: readonly Client[] = ['claude-code', 'codex', 'cursor', 'other'];
export const CLIENT_NAMES: Record<Client, string> = { 'claude-code': 'Claude Code', codex: 'Codex', cursor: 'Grok Build (Cursor)', other: 'Other' };
/** Each client's own mark, from the console's logo files. Other has none; the page draws a plain glyph. */
export const CLIENT_LOGOS: Record<Client, string> = {
  'claude-code': '/logos/claude.png', codex: '/logos/codex.png', cursor: '/logos/grok.png', other: '',
};

/** The address, on the origin the console is open at: the console passes it on to the gateway. */
export const addressAt = (origin: string): string => `${origin}/api/harness/v1/mcp`;

/** What a person should know about an address before using it elsewhere: 'local' is reached from this computer only;
 *  'plain' is reached over a network without encryption, and the key travels with every request. */
export function reachOf(origin: string): 'local' | 'plain' | 'ok' {
  let u: URL;
  try { u = new URL(origin); } catch { return 'ok'; }
  const h = u.hostname;
  if (h === 'localhost' || h.endsWith('.localhost') || h === '[::1]' || /^127(\.\d+){3}$/.test(h)) return 'local';
  return u.protocol === 'http:' ? 'plain' : 'ok';
}

export const claudeCommand = (url: string, key: string): string =>
  `claude mcp add --transport http ${SERVER} ${url} --header "Authorization: Bearer ${key}" --scope user`;
export const codexExport = (key: string): string => `export ${KEY_ENV}="${key}"`;
export const codexConfig = (url: string): string =>
  `[mcp_servers.${SERVER}]\nurl = "${url}"\nbearer_token_env_var = "${KEY_ENV}"`;
export const cursorConfig = (url: string, key: string): string =>
  JSON.stringify({ mcpServers: { [SERVER]: { url, headers: { Authorization: `Bearer ${key}` } } } }, null, 2);
export const authHeader = (key: string): string => `Authorization: Bearer ${key}`;
