// One TradingAgents loop per turn. Only the Python runner can dispatch a workspace tool.
import { createInterface } from "node:readline";
import OpenAI from "openai";
import { z } from "zod";
import { runAgent } from "tradingagents/src/agents/loop.ts";
import { randomUUID } from "node:crypto";
import { calendarContext } from "tradingagents/src/engine/calendar.ts";
import { TurnRuntime } from "tradingagents/src/engine/delegation.ts";
import { EvidenceStore, restoreEvidence } from "tradingagents/src/tools/evidence-store.ts";
import { evidenceTool } from "tradingagents/src/tools/evidence.ts";
import { yahooProvider } from "tradingagents/src/data/yahoo/provider.ts";
import { PolymarketClient } from "tradingagents/src/data/polymarket/client.ts";
import { polymarketProvider } from "tradingagents/src/data/polymarket/provider.ts";
import { TauricClient } from "tradingagents/src/data/tauric/client.ts";
import { tauricProvider } from "tradingagents/src/data/tauric/provider.ts";
import { builtinCatalog, matchTools, withSkills } from "tradingagents/src/agents/catalog.ts";
import { mainPrompt } from "tradingagents/src/agents/prompts.ts";
import { APP_NAME } from "tradingagents/src/contracts/index.ts";
import { CAPABILITY_LABELS, route } from "tradingagents/src/data/router.ts";
import { computeTools, dataTools } from "tradingagents/src/tools/catalog.ts";
import { DEFAULT_LIMITS } from "tradingagents/src/contracts/limits.ts";
import { ToolRegistry } from "tradingagents/src/tools/registry.ts";
import { defineTool, ToolRefusalError } from "tradingagents/src/tools/tool.ts";

function nativeTools(providers, disabled = [], clock = () => new Date()) {
  const blocked = new Set(disabled);
  const { capabilities, available } = route(providers);
  const data = [];
  const unavailable = [];
  const missing = new Set();
  for (const [capability, tool] of dataTools(capabilities, clock)) {
    if (blocked.has(tool.name)) continue;
    if (available.has(capability)) {
      data.push(tool);
    } else {
      missing.add(CAPABILITY_LABELS[capability]);
      unavailable.push(tool.name);
    }
  }

  const names = data.map(tool => tool.name);
  const catalog = builtinCatalog();
  const missingAgents = [];
  const agents = blocked.has("run_agent") ? [] : catalog.agents.flatMap(agent => {
    const match = matchTools(agent.tools, names);
    if (match.missing.length) {
      missingAgents.push(agent.name);
      return [];
    }
    return [{ ...agent, tools: match.tools, prompt: withSkills(agent, catalog.skills) }];
  });

  return {
    data,
    compute: computeTools().filter(tool => !blocked.has(tool.name)),
    agents,
    unavailable,
    missingAgents,
    system: mainPrompt({ app: APP_NAME, missing: [...missing], keyAdds: false }),
  };
}

function messagesFor({ system, messages }) {
  const out = [{ role: "system", content: system }];
  for (const message of messages) {
    if (message.role === "user") {
      out.push({ role: "user", content: message.text });
    } else if (message.role === "tool") {
      for (const result of message.results) {
        out.push({ role: "tool", tool_call_id: result.callId, content: result.output });
      }
    } else if (message.role === "assistant") {
      const text = message.parts.filter(p => p.type === "text").map(p => p.text).join("");
      const calls = message.parts.filter(p => p.type === "tool-call").map(p => ({
        id: p.callId, type: "function", function: { name: p.name, arguments: JSON.stringify(p.args) },
      }));
      out.push({ role: "assistant", content: text, ...(calls.length && { tool_calls: calls }) });
    }
  }
  return out;
}

// Some failures include the underlying exception or a provider's response.
function toolFailure(error) {
  const safe = ["invalid_arguments", "cancelled", "data_rate_limited", "data_quota", "data_full"];
  return safe.includes(error?.kind) && error.message ? error.message : "Tool call failed.";
}

function modelClient({ model, base, token }) {
  const client = new OpenAI({ baseURL: base, apiKey: token, maxRetries: 0 });
  return {
    model,
    async *stream(request, signal) {
      const tools = request.tools.map(({ name, description, inputSchema }) => ({
        type: "function", function: { name, description, parameters: inputSchema },
      }));
      let completion;
      try {
        completion = await client.chat.completions.create({
          model, messages: messagesFor(request),
          ...(tools.length && { tools, tool_choice: request.toolChoice ?? "auto" }),
        }, { signal });
      } catch (error) {
        const kind = error.code === "context_length_exceeded" ? "context"
          : error.code === "content_filter" ? "content_filter" : "provider";
        const retryable = !signal?.aborted && kind === "provider" &&
          (error.status === 429 || (error.status >= 500 && error.status < 600) ||
           error instanceof OpenAI.APIConnectionError);
        yield { type: "error", error: { kind, message: "Model request failed.", retryable } };
        return;
      }
      const { message, finish_reason: finish } = completion.choices[0];
      if (message.refusal) {
        yield { type: "finish", reason: "content-filter" };
        return;
      }
      if (message.content) yield { type: "text", text: message.content };
      if (message.tool_calls?.length) {
        // The loop finds a call by its id alone: one that comes twice in a reply, or empty, gets one of its own.
        const ids = new Set();
        for (const call of message.tool_calls) {
          if (call.type !== "function") throw new Error("Unsupported tool call");
          let args;
          try {
            args = JSON.parse(call.function.arguments);
          } catch {
            // An invalid object must fail the registry's validation even for an argumentless tool.
            args = null;
          }
          const callId = call.id && !ids.has(call.id) ? call.id : "call_" + randomUUID().replaceAll("-", "");
          ids.add(callId);
          yield { type: "tool-call", name: call.function.name, callId, args };
        }
      }
      const usage = completion.usage;
      yield {
        type: "finish",
        reason: finish === "tool_calls" ? "tool-calls" : finish === "content_filter" ? "content-filter" : finish,
        ...(usage && { usage: { inputTokens: usage.prompt_tokens, outputTokens: usage.completion_tokens } }),
      };
    },
  };
}

function send(message) {
  process.stdout.write(JSON.stringify(message) + "\n");
}

async function turn(read, signal) {
  const job = await read();
  const providers = {
    yahoo: yahooProvider(),
    polymarket: polymarketProvider(new PolymarketClient()),
  };
  // The runner's relay holds the person's key and adds it on the way out.
  if (job.dataBase) providers.tauric = tauricProvider(new TauricClient({ apiKey: "relay", baseUrl: job.dataBase }));
  const { data, compute, agents, unavailable, missingAgents, system: prompt } = nativeTools(providers, job.disabled);
  const missing = [];
  if (unavailable.length) missing.push("tools " + unavailable.join(", "));
  if (missingAgents.length) missing.push("specialists " + missingAgents.join(", "));
  // Once per conversation: a notice is shown above the answer, and every turn would repeat it.
  if (missing.length && !job.history.length) {
    const why = job.dataBase ? "Unavailable: " : "Unavailable without a TAURIC_API_KEY secret in the environment: ";
    send({ type: "notice", text: why + missing.join("; ") + "." });
  }
  const core = [...compute];
  if (!job.disabled.includes("evidence")) core.push(evidenceTool([...data, ...compute]));
  const rows = [];
  const evidence = new EvidenceStore(batch => rows.push(...batch), job.evidence);
  const client = modelClient(job);
  const id = randomUUID();
  const calendar = calendarContext(new Date());
  const usage = { inputTokens: 0, outputTokens: 0 };
  // The Python bridge already reports workspace and MCP calls.
  const bridged = new Set(job.tools.map(tool => tool.name));
  const active = new Map();
  function emit(run, event) {
    if (event.type === "notice") {
      send({ type: "notice", text: event.text });
    } else if (event.type === "tool.called" && !bridged.has(event.name)) {
      const call = randomUUID();
      active.set(run + ":" + event.call, call);
      send({ type: "tool_use", id: call, name: event.name, input: event.args });
    } else if (event.type === "tool.completed" || event.type === "tool.failed") {
      const key = run + ":" + event.call;
      const call = active.get(key);
      if (!call) return;
      active.delete(key);
      const failed = event.type === "tool.failed";
      send({ type: "tool_result", tool_use_id: call, is_error: failed,
        content: failed ? toolFailure(event.error) : event.summary });
    }
    if (event.type !== "model.step.completed") return;
    for (const part of [event.usage, event.setAside]) {
      if (!part) continue;
      usage.inputTokens += part.inputTokens;
      usage.outputTokens += part.outputTokens;
    }
  }
  const runtime = new TurnRuntime({
    session: job.session, turn: id, main: id, client, data, core, evidence, agents,
    skills: [], calendar, model: {}, limits: DEFAULT_LIMITS, clock: () => new Date(),
    spentTokens: () => usage.inputTokens + usage.outputTokens,
    emit: (run, _parent, event) => emit(run, event),
  });
  const registry = new ToolRegistry();
  let asked = false;
  // The loop can still visit sibling calls after ask_user ends the turn.
  function register(tool) {
    if (job.disabled.includes(tool.name)) return;
    registry.add({ ...tool, async run(args, context) {
      if (asked) throw new ToolRefusalError("Waiting for the person's answer.");
      return tool.run(args, context);
    } });
  }
  for (const tool of runtime.tools()) register(tool);
  let sequence = 0;
  for (const { name, description, parameters } of job.tools) {
    register(defineTool({
      name, description, input: z.fromJSONSchema(parameters), kind: "control", parallelSafe: false,
      async run(args) {
        send({ type: "call", id: "ta-" + ++sequence, name, args });
        const reply = await read();
        if (reply.error) throw new ToolRefusalError(reply.error);
        if (reply.ends) asked = true;
        return reply;
      },
    }));
  }
  const system = [
    prompt, calendar, runtime.agentList(),
    "Distinguish reported data from estimates. Identify missing information and label the report as not investment advice.",
    registry.list().some(tool => tool.name === "ask_user")
      ? "Use ask_user for missing input. Ask alone and wait for the next turn."
      : "No person is available to answer questions. State any gaps without inventing missing data.",
    job.instructions,
  ].filter(Boolean).join("\n\n");
  try {
    const caps = { ...DEFAULT_LIMITS.question };
    if (job.maxTurns > 0) caps.steps = job.maxTurns;
    const { status, answer, messages, error } = await runAgent({
      name: "main", system, tools: registry.list().map(t => t.name), caps, contextWindow: 200_000,
    }, job.prompt, {
      registry, client, signal, emit: event => emit(id, event),
      evidence: (step, abort) => evidence.scope(id, id, step, abort),
    }, job.history);
    const { records } = restoreEvidence(rows, new Set([id]));
    send({ type: "result", status, answer, usage, messages, records, errorKind: error?.kind });
  } finally {
    evidence.closeTurn(id);
    await runtime.close();
  }
}

async function main() {
  const lines = createInterface({ input: process.stdin, crlfDelay: Infinity });
  const input = lines[Symbol.asyncIterator]();
  const controller = new AbortController();
  process.once("SIGTERM", () => controller.abort());
  try {
    await turn(async () => {
      const { done, value } = await input.next();
      if (done) throw new Error("Runner disconnected");
      return JSON.parse(value);
    }, controller.signal);
  } finally {
    lines.close();
    process.stdin.pause();
  }
}

main().catch(() => {
  // Provider errors can include request details. Keep them out of the runner transcript.
  send({ type: "error" });
  process.exitCode = 1;
});
