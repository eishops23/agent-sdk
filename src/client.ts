// ─────────────────────────────────────────────────────────────
// @rends/agent-sdk — RendsClient
//
// 5-stage governance pipeline:
//   beforeAction → policyCheck → decisionReturn → executionGate → telemetryEmit
//
// Targets:
//   POST /v1/compliance/check-action  (comply engine via gateway)
//   POST /v1/telemetry/ingest         (govern engine via gateway)
// ─────────────────────────────────────────────────────────────

import { createHash } from 'node:crypto';
import type {
  RendsClientConfig,
  ActionContext,
  CheckActionResponse,
  GovernResult,
  GovernanceEvent,
  ExecutionResult,
  TelemetryPayload,
  ToolFunction,
  EnforcementMode,
  ApiErrorEnvelope,
} from './types.js';
import { ConfigError, GovernanceBlockError, PolicyCheckTimeoutError, ApiError } from './errors.js';
import { SDK_VERSION } from './version.js';

export class RendsClient {
  private readonly cfg: {
    apiKey: string;
    orgId: string;
    agentId: string;
    endpoint: string;
    mode: EnforcementMode;
    timeoutMs: number;
    retries: number;
    failOpen: boolean;
    headers: Record<string, string>;
    onDecision?: (event: GovernanceEvent) => void;
    onError?: (error: Error, context: ActionContext) => void;
  };

  /** Pending telemetry for batch flush */
  private telemetryBuffer: TelemetryPayload[] = [];
  private flushTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(config: RendsClientConfig) {
    if (!config.apiKey?.startsWith('ac_live_')) {
      throw new ConfigError('apiKey must start with ac_live_');
    }
    if (!config.orgId) throw new ConfigError('orgId is required');
    if (!config.agentId) throw new ConfigError('agentId is required');

    this.cfg = {
      apiKey: config.apiKey,
      orgId: config.orgId,
      agentId: config.agentId,
      endpoint: (config.endpoint ?? 'https://agentcompliant.ai/api').replace(/\/$/, ''),
      mode: config.mode ?? 'enforce',
      timeoutMs: config.timeoutMs ?? 10_000,
      retries: config.retries ?? 2,
      failOpen: config.failOpen ?? false,
      headers: config.headers ?? {},
      onDecision: config.onDecision,
      onError: config.onError,
    };
  }

  get mode(): EnforcementMode { return this.cfg.mode; }
  get agentId(): string { return this.cfg.agentId; }
  get orgId(): string { return this.cfg.orgId; }
  get version(): string { return SDK_VERSION; }

  // ─── Primary API ───────────────────────────────────────────

  /**
   * govern() — wraps a tool function through the full 5-stage pipeline.
   *
   * @example
   * ```ts
   * const result = await client.govern(
   *   {
   *     actionType: 'database_query',
   *     actionName: 'select_users',
   *     resourceType: 'customer_records',
   *     inputSummary: 'SELECT * FROM users WHERE region = us-east-1',
   *     metadata: { dataClassification: 'pii' }
   *   },
   *   async (params) => db.query(params.query)
   * );
   * ```
   */
  async govern<T>(
    action: ActionContext,
    toolFn: ToolFunction<T>,
    framework: string = 'direct'
  ): Promise<GovernResult<T>> {
    const pipelineStart = performance.now();

    // Stage 1: beforeAction — validate
    this.validateAction(action);

    // Stage 2+3: policyCheck + decisionReturn
    let check: CheckActionResponse;
    try {
      check = await this.policyCheck(action);
    } catch (err) {
      if (this.cfg.failOpen) {
        check = { allowed: true, status: 'pass', violations: [], warnings: [] };
      } else {
        throw err;
      }
    }

    // Stage 4: executionGate
    const execResult = await this.executionGate(check, action, toolFn);
    const totalMs = Math.round(performance.now() - pipelineStart);

    // Stage 5: telemetryEmit
    const telemetryStatus = check.status === 'block' ? 'blocked' as const
      : execResult.success ? 'completed' as const : 'failed' as const;

    const telemetryId = await this.telemetryEmit({
      agentId: this.cfg.agentId,
      actionType: action.actionType,
      actionName: action.actionName,
      inputHash: this.computeInputHash(action),
      outputSummary: execResult.outputSummary ?? null,
      reasoning: check.violations[0]?.message ?? check.warnings[0]?.message ?? null,
      status: telemetryStatus,
      riskLevel: check.status === 'block' ? 'high' : check.status === 'warn' ? 'medium' : 'low',
      complianceStatus: check.status,
      durationMs: execResult.durationMs,
      tokenUsage: execResult.tokenUsage ?? null,
      parentActionId: action.metadata?.parentActionId ?? null,
      framework,
      sdkVersion: SDK_VERSION,
      timestamp: new Date().toISOString(),
    }, check.status === 'block');

    // Callback
    const event: GovernanceEvent = { action, checkResult: check, executionResult: execResult, totalMs };
    this.cfg.onDecision?.(event);

    return {
      allowed: check.allowed,
      status: check.status,
      executed: execResult.success || execResult.error !== undefined,
      result: execResult.value as T | undefined,
      check,
      telemetryActionId: telemetryId,
      totalMs,
    };
  }

  // ─── Individual Pipeline Stages ────────────────────────────

  /**
   * Stage 1: Validate action shape.
   */
  private validateAction(action: ActionContext): void {
    if (!action.actionType) throw new ConfigError('actionType is required');
    if (!action.actionName) throw new ConfigError('actionName is required');
    if (!action.resourceType) throw new ConfigError('resourceType is required');
  }

  /**
   * Stages 2+3: Call check-action and parse response.
   * Public for pre-flight checks without execution.
   */
  async policyCheck(action: ActionContext): Promise<CheckActionResponse> {
    const url = `${this.cfg.endpoint}/compliance/check-action`;

    const body = {
      orgId: this.cfg.orgId,
      agentId: this.cfg.agentId,
      actionType: action.actionType,
      actionName: action.actionName,
      resourceType: action.resourceType,
      input_summary: action.inputSummary ?? '',
    };

    const raw = await this.httpPost(url, body);

    // Parse into typed response with defensive defaults
    return {
      allowed: typeof raw.allowed === 'boolean' ? raw.allowed : true,
      status: (['pass', 'warn', 'block'].includes(String(raw.status ?? '')) ? raw.status : 'pass') as CheckActionResponse['status'],
      violations: Array.isArray(raw.violations) ? raw.violations : [],
      warnings: Array.isArray(raw.warnings) ? raw.warnings : [],
    };
  }

  /**
   * Stage 4: Execute or block based on check result + mode.
   */
  private async executionGate<T>(
    check: CheckActionResponse,
    action: ActionContext,
    toolFn: ToolFunction<T>,
  ): Promise<ExecutionResult & { value?: T }> {
    const { mode } = this.cfg;

    // Dry-run: never execute
    if (mode === 'dry-run') {
      return {
        success: true,
        outputSummary: `[dry-run] Would have ${check.status === 'block' ? 'blocked' : 'executed'} action`,
        durationMs: 0,
      };
    }

    // Enforce: block = throw
    if (mode === 'enforce' && check.status === 'block') {
      throw new GovernanceBlockError(check, action);
    }

    // Execute (enforce+allowed/warn, or monitor mode)
    const start = performance.now();
    try {
      const value = await toolFn(action.metadata ?? {});
      const durationMs = Math.round(performance.now() - start);
      return {
        success: true,
        outputSummary: summarizeOutput(value),
        durationMs,
        value,
      };
    } catch (err) {
      const durationMs = Math.round(performance.now() - start);
      this.cfg.onError?.(err instanceof Error ? err : new Error(String(err)), action);
      return {
        success: false,
        error: err instanceof Error ? err.message : String(err),
        durationMs,
      };
    }
  }

  /**
   * Stage 5: Send telemetry to POST /v1/telemetry/ingest.
   * Blocks are sent immediately; everything else is batched.
   */
  private async telemetryEmit(
    payload: TelemetryPayload,
    immediate: boolean,
  ): Promise<string | undefined> {
    if (immediate) {
      return this.telemetrySendImmediate(payload);
    }

    this.telemetryBuffer.push(payload);
    if (this.telemetryBuffer.length >= 10) {
      void this.flushTelemetry();
    } else if (!this.flushTimer) {
      this.flushTimer = setTimeout(() => {
        this.flushTimer = null;
        void this.flushTelemetry();
      }, 5_000);
    }
    return undefined;
  }

  private async telemetrySendImmediate(payload: TelemetryPayload): Promise<string | undefined> {
    try {
      const url = `${this.cfg.endpoint}/telemetry/ingest`;
      const raw = await this.httpPost(url, payload);
      return raw.actionId as string | undefined;
    } catch {
      return undefined; // Fire-and-forget
    }
  }

  /** Flush all pending telemetry. Call before process exit. */
  async drain(): Promise<void> {
    if (this.flushTimer) {
      clearTimeout(this.flushTimer);
      this.flushTimer = null;
    }
    await this.flushTelemetry();
  }

  private async flushTelemetry(): Promise<void> {
    if (this.telemetryBuffer.length === 0) return;
    const batch = this.telemetryBuffer.splice(0);
    try {
      const url = `${this.cfg.endpoint}/telemetry/ingest/batch`;
      await this.httpPost(url, { actions: batch });
    } catch {
      // Fire-and-forget — don't block agent execution
    }
  }

  // ─── Convenience ──────────────────────────────────────────

  /** Quick pre-flight check without execution or telemetry. */
  async checkPolicy(action: ActionContext): Promise<CheckActionResponse> {
    return this.policyCheck(action);
  }

  /** Create a scoped sub-client with a different enforcement mode. */
  withMode(mode: EnforcementMode): RendsClient {
    return new RendsClient({ ...this.cfg, mode });
  }

  // ─── HTTP Layer ───────────────────────────────────────────

  private async httpPost(url: string, body: unknown): Promise<Record<string, unknown>> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.cfg.timeoutMs);

    let lastError: Error | undefined;

    for (let attempt = 1; attempt <= this.cfg.retries + 1; attempt++) {
      try {
        const response = await fetch(url, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${this.cfg.apiKey}`,
            'X-Agent-ID': this.cfg.agentId,
            'X-SDK-Version': SDK_VERSION,
            ...this.cfg.headers,
          },
          body: JSON.stringify(body),
          signal: controller.signal,
        });

        clearTimeout(timer);

        if (!response.ok) {
          const errorBody = await response.json().catch(() => ({
            error: { code: `HTTP_${response.status}`, message: response.statusText, request_id: '', timestamp: '' }
          }));

          // Don't retry 4xx
          if (response.status >= 400 && response.status < 500) {
            throw new ApiError(response.status, errorBody as ApiErrorEnvelope);
          }
          throw new ApiError(response.status, errorBody as ApiErrorEnvelope);
        }

        return await response.json() as Record<string, unknown>;
      } catch (err) {
        if (err instanceof Error && err.name === 'AbortError') {
          clearTimeout(timer);
          throw new PolicyCheckTimeoutError(this.cfg.timeoutMs);
        }
        if (err instanceof ApiError && err.statusCode >= 400 && err.statusCode < 500) {
          throw err;
        }
        lastError = err instanceof Error ? err : new Error(String(err));
        if (attempt < this.cfg.retries + 1) {
          await sleep(attempt * 200);
          continue;
        }
      }
    }

    clearTimeout(timer);
    throw lastError ?? new Error('HTTP request failed');
  }

  // ─── Helpers ──────────────────────────────────────────────

  /** SHA-256 hash of action context for audit trail input_hash field. */
  private computeInputHash(action: ActionContext): string {
    const data = {
      actionType: action.actionType,
      actionName: action.actionName,
      resourceType: action.resourceType,
      inputSummary: action.inputSummary ?? '',
    };
    const canonical = JSON.stringify(data, Object.keys(data).sort());
    return createHash('sha256').update(canonical).digest('hex');
  }
}

function summarizeOutput(value: unknown): string {
  if (value === undefined || value === null) return '';
  const str = typeof value === 'string' ? value : JSON.stringify(value);
  return str.length > 1024 ? str.slice(0, 1021) + '...' : str;
}

function sleep(ms: number): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, ms));
}
