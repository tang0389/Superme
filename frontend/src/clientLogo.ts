import claude from './assets/clients/claude.svg'
import claudeCode from './assets/clients/claude-code.svg'
import codex from './assets/clients/codex.svg'
import mcp from './assets/clients/mcp.svg'

const logos: Record<string, string> = { 'claude-ai': claude, 'claude-code': claudeCode, 'codex-mcp-client': codex }

/** The logo for the name a client reports; the MCP mark for any other. */
export const clientLogo = (name: string) => logos[name] ?? mcp
