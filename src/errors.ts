// ─────────────────────────────────────────────────────────────
// @rends/agent-sdk — Error Classes
// Maps to AC-XXXX error catalog from shared/src/errors/catalog.ts
// ─────────────────────────────────────────────────────────────

import type { CheckActionResponse, ActionContext, ApiErrorEnvelope } from './types.js';

/** Base SDK error */
export class RendsError extends Error {
  public readonly code: string;

  constructor(message: string, code: string) {
    super(message);
    this.name = 'RendsError';
    this.code = code;
  }
}

/** Thrown when check-action returns status=block in enforce mode */
export class GovernanceBlockError extends RendsError {
  public readonly check: CheckActionResponse;
  public readonly action: ActionContext;

  constructor(check: CheckActionResponse, action: ActionContext) {
    const firstViolation = check.violations[0];
    const reason = firstViolation?.message ?? 'Action blocked by governance policy';
    super(reason, 'GOVERNANCE_BLOCK');
    this.name = 'GovernanceBlockError';
    this.check = check;
    this.action = action;
  }
}

/** Thrown when the platform API returns an AC-XXXX error */
export class ApiError extends RendsError {
  public readonly statusCode: number;
  public readonly acCode: string;
  public readonly details: unknown;
  public readonly requestId: string;

  constructor(statusCode: number, envelope: ApiErrorEnvelope) {
    super(
      envelope.error.message,
      'API_ERROR'
    );
    this.name = 'ApiError';
    this.statusCode = statusCode;
    this.acCode = envelope.error.code;
    this.details = envelope.error.details;
    this.requestId = envelope.error.request_id;
  }
}

/** Thrown when the platform API is unreachable */
export class PolicyCheckTimeoutError extends RendsError {
  public readonly timeoutMs: number;

  constructor(timeoutMs: number) {
    super(`Policy check timed out after ${timeoutMs}ms`, 'POLICY_CHECK_TIMEOUT');
    this.name = 'PolicyCheckTimeoutError';
    this.timeoutMs = timeoutMs;
  }
}

/** Thrown when client config is invalid */
export class ConfigError extends RendsError {
  constructor(message: string) {
    super(message, 'CONFIG_ERROR');
    this.name = 'ConfigError';
  }
}
