// ─────────────────────────────────────────────────────────────
// @rends/agent-sdk — LangChain Adapter
//
// Pattern 1: governTool() — wraps tool with enforcement
// Pattern 2: createRendsCallback() — monitor-only telemetry
// ─────────────────────────────────────────────────────────────

import { RendsClient } from '../client.js';
import type { ActionContext, CheckActionResponse } from '../types.js';

const FRAMEWORK = 'langchain';

// ─── Minimal LangChain interface (avoids hard dependency) ────

interface LangChainTool {
  name: string;
  description: string;
  invoke(input: unknown, config?: unknown): Promise<unknown>;
}

// ─── Pattern 1: Tool Wrapper ─────────────────────────────────

/**
 * Wraps a LangChain tool with Rends governance enforcement.
 *
 * @example
 * ```ts
 * import { RendsClient } from '@rends/agent-sdk';
 * import { governTool } from '@rends/agent-sdk/adapters/langchain';
 * import { TavilySearchResults } from '@langchain/community/tools/tavily_search';
 *
 * const client = new RendsClient({
 *   apiKey: 'ac_live_...',
 *   orgId: '...',
 *   agentId: '...',
 * });
 * const search = new TavilySearchResults();
 * const governed = governTool(client, search, 'web_search');
 *
 * const result = await governed.invoke('latest AI regulations');
 * ```
 */
export function governTool(
  client: RendsClient,
  tool: LangChainTool,
  resourceType: string = 'tool',
  contextDefaults?: ActionContext['metadata']
): LangChainTool {
  return {
    name: tool.name,
    description: tool.description,

    async invoke(input: unknown, config?: unknown): Promise<unknown> {
      const inputStr = typeof input === 'string' ? input
        : typeof input === 'object' && input !== null ? JSON.stringify(input)
        : String(input);

      const action: ActionContext = {
        actionType: 'tool_call',
        actionName: tool.name,
        resourceType,
        inputSummary: inputStr.slice(0, 8000),
        metadata: {
          sourceFramework: FRAMEWORK,
          ...contextDefaults,
        },
      };

      const result = await client.govern(
        action,
        async () => tool.invoke(input, config),
        FRAMEWORK
      );

      return result.result;
    },
  };
}

/**
 * Wrap multiple LangChain tools at once.
 */
export function governTools(
  client: RendsClient,
  tools: LangChainTool[],
  resourceType: string = 'tool',
  contextDefaults?: ActionContext['metadata']
): LangChainTool[] {
  return tools.map(t => governTool(client, t, resourceType, contextDefaults));
}

// ─── Pattern 2: Callback Handler (monitor-only) ─────────────

interface CallbackHandlerMethods {
  handleToolStart?(
    tool: { name: string; description?: string },
    input: string,
    runId: string,
    parentRunId?: string,
  ): Promise<void>;
  handleToolEnd?(output: string, runId: string): Promise<void>;
  handleToolError?(error: Error, runId: string): Promise<void>;
}

/**
 * LangChain callback handler for monitor-only governance telemetry.
 * Logs tool calls to Rends without blocking execution.
 *
 * @example
 * ```ts
 * const callback = createRendsCallback(client);
 * const agent = createReactAgent({ llm, tools, callbacks: [callback] });
 * ```
 */
export function createRendsCallback(
  client: RendsClient,
  resourceType: string = 'tool'
): CallbackHandlerMethods & { name: string } {
  const pending = new Map<string, {
    action: ActionContext;
    check: CheckActionResponse | null;
    startMs: number;
  }>();

  return {
    name: 'RendsGovernanceCallback',

    async handleToolStart(tool, input, runId, parentRunId) {
      const action: ActionContext = {
        actionType: 'tool_call',
        actionName: tool.name,
        resourceType,
        inputSummary: input.slice(0, 8000),
        metadata: {
          sourceFramework: FRAMEWORK,
          traceId: runId,
          parentActionId: parentRunId,
        },
      };

      let check: CheckActionResponse | null = null;
      try {
        check = await client.policyCheck(action);
      } catch {
        // Monitor mode — don't block
      }

      pending.set(runId, { action, check, startMs: performance.now() });
    },

    async handleToolEnd(_output, runId) {
      const entry = pending.get(runId);
      if (!entry) return;
      pending.delete(runId);
      // Telemetry logged — callback handler monitors, doesn't enforce
    },

    async handleToolError(_error, runId) {
      const entry = pending.get(runId);
      if (!entry) return;
      pending.delete(runId);
    },
  };
}
