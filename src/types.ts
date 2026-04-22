// ─────────────────────────────────────────────────────────────
// @rends/agent-sdk — Type Definitions
// Matches: govern.agent_actions schema, comply check-action API,
//          shared error envelope, shared hash-chain
// ─────────────────────────────────────────────────────────────

/** Enforcement mode */
export type EnforcementMode = 'enforce' | 'monitor' | 'dry-run';

/** check-action response status */
export type CheckStatus = 'pass' | 'warn' | 'block';

/** Risk level for agent_actions table (varchar 20) */
export type RiskLevel = 'low' | 'medium' | 'high' | 'critical';

/** SDK client configuration */
export interface RendsClientConfig {
  /** API key with `ac_live_` prefix */
  apiKey: string;

  /** Organization ID (uuid) — validated server-side against API key */
  orgId: string;

  /** Agent ID registered in the Deploy engine (uuid) */
  agentId: string;

  /** Platform API endpoint (default: https://agentcompliant.ai/api) */
  endpoint?: string;

  /** Enforcement mode (default: 'enforce') */
  mode?: EnforcementMode;

  /** Request timeout in ms (default: 10000) */
  timeoutMs?: number;

  /** Retry count for transient failures (default: 2) */
  retries?: number;

  /** Custom headers */
  headers?: Record<string, string>;

  /** Called on every governance decision */
  onDecision?: (event: GovernanceEvent) => void;

  /** Called on SDK errors */
  onError?: (error: Error, context: ActionContext) => void;

  /** Fail-open on policy check timeout/error (default: false) */
  failOpen?: boolean;
}

/**
 * Describes an agent action to be governed.
 * Field names match the check-action Zod schema exactly.
 */
export interface ActionContext {
  /** Action type (max 200): tool_call, api_request, data_access, etc. */
  actionType: string;

  /** Action name (max 500): database_query, send_email, etc. */
  actionName: string;

  /** Resource type (max 200): customer_records, email_server, file_system, etc. */
  resourceType: string;

  /** Free-text summary of the input (max 8000). Sent as input_summary. */
  inputSummary?: string;

  /** Additional metadata for SDK telemetry (not sent to check-action) */
  metadata?: {
    purpose?: string;
    dataClassification?: 'public' | 'internal' | 'confidential' | 'pii' | 'restricted';
    sourceFramework?: string;
    traceId?: string;
    parentActionId?: string;
    [key: string]: unknown;
  };
}

/** Rule violation from check-action response */
export interface RuleViolation {
  ruleId: string;
  ruleName: string;
  actionType: string;
  message: string;
  severity: string;
}

/**
 * Response from POST /compliance/check-action
 * Matches RealTimeCheckActionResult exactly.
 */
export interface CheckActionResponse {
  /** Whether the action is allowed */
  allowed: boolean;
  /** pass = all clear, warn = allowed with warnings, block = denied */
  status: CheckStatus;
  /** Rules that returned severity=block */
  violations: RuleViolation[];
  /** Rules that returned warnings */
  warnings: RuleViolation[];
}

/** Standard AC error envelope from the server */
export interface ApiErrorEnvelope {
  error: {
    code: string;
    message: string;
    details?: unknown;
    request_id: string;
    engine?: string;
    timestamp: string;
  };
}

/** Combined governance event for callbacks */
export interface GovernanceEvent {
  action: ActionContext;
  checkResult: CheckActionResponse;
  executionResult?: ExecutionResult;
  totalMs: number;
}

/** Result of executing the governed tool */
export interface ExecutionResult {
  success: boolean;
  outputSummary?: string;
  durationMs: number;
  tokenUsage?: { input: number; output: number; total: number };
  error?: string;
}

/** Telemetry payload sent to POST /v1/telemetry/ingest */
export interface TelemetryPayload {
  agentId: string;
  actionType: string;
  actionName: string;
  inputHash: string;
  outputSummary: string | null;
  reasoning: string | null;
  status: 'completed' | 'failed' | 'blocked' | 'escalated';
  riskLevel: RiskLevel;
  complianceStatus: string | null;
  durationMs: number | null;
  tokenUsage: { input?: number; output?: number; total?: number } | null;
  parentActionId: string | null;
  framework: string;
  sdkVersion: string;
  timestamp: string;
}

/** High-level result from client.govern() */
export interface GovernResult<T = unknown> {
  /** Whether the action was allowed */
  allowed: boolean;
  /** pass / warn / block */
  status: CheckStatus;
  /** Whether the tool function was executed */
  executed: boolean;
  /** The tool function return value (undefined if blocked) */
  result?: T;
  /** Full check-action response */
  check: CheckActionResponse;
  /** Telemetry action ID (from ingest response) */
  telemetryActionId?: string;
  /** Total pipeline duration in ms */
  totalMs: number;
}

/** Tool function signature */
export type ToolFunction<T = unknown> = (
  params: Record<string, unknown>
) => T | Promise<T>;
