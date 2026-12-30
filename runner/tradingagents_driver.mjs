// One TradingAgents loop per turn. Only the Python runner can dispatch a workspace tool.
import { createInterface } from "node:readline";
import OpenAI from "openai";
import { z } from "zod";
import { runAgent } from "tradingagents/src/agents/loop.ts";
import { DATA_NOT_INSTRUCTIONS } from "tradingagents/src/agents/prompts.ts";
import { DEFAULT_LIMITS } from "tradingagents/src/contracts/limits.ts";
import { ToolRegistry } from "tradingagents/src/tools/registry.ts";
import { defineTool, ToolRefusalError } from "tradingagents/src/tools/tool.ts";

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

function modelClient({ model, base, token }) {
  const client = new OpenAI({ baseURL: base, apiKey: token, maxRetries: 0 });
  return {
    model,
    async *stream(request, signal) {
      const tools = request.tools.map(({ name, description, inputSchema }) => ({
        type: "function", function: { name, description, parameters: inputSchema },
      }));
      const completion = await client.chat.completions.create({
        model, messages: messagesFor(request),
        ...(tools.length && { tools, tool_choice: request.toolChoice ?? "auto" }),
      }, { signal });
      const { message, finish_reason: finish } = completion.choices[0];
      if (message.content) yield { type: "text", text: message.content };
      if (finish === "tool_calls") {
        for (const call of message.tool_calls ?? []) {
          if (call.type !== "function") throw new Error("Unsupported tool call");
          let args;
          try {
            args = JSON.parse(call.function.arguments);
          } catch {
            // An invalid object must fail the registry's validation even for an argumentless tool.
            args = null;
          }
          yield { type: "tool-call", name: call.function.name, callId: call.id, args };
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
  const registry = new ToolRegistry();
  let asked = false;
  let sequence = 0;
  for (const { name, description, parameters } of job.tools) {
    registry.add(defineTool({
      name, description, input: z.fromJSONSchema(parameters), kind: "control", parallelSafe: false,
      async run(args) {
        // ends stops the next model step, but the loop still visits siblings in this step.
        if (asked) throw new ToolRefusalError("Waiting for the person's answer.");
        send({ type: "call", id: "ta-" + ++sequence, name, args });
        const reply = await read();
        if (reply.error) throw new ToolRefusalError(reply.error);
        if (reply.ends) asked = true;
        return reply;
      },
    }));
  }
  const system = [
    "Research listed companies using the available tools. Cite the source and date of each figure.",
    "Distinguish reported data from estimates. Identify missing information and label the report as not investment advice.",
    DATA_NOT_INSTRUCTIONS,
    registry.list().some(tool => tool.name === "ask_user")
      ? "Use ask_user for missing input. Ask alone and wait for the next turn."
      : "No person is available to answer questions. State any gaps without inventing missing data.",
    job.instructions,
  ].filter(Boolean).join("\n\n");
  const outcome = await runAgent({
    name: "main", system, tools: registry.list().map(t => t.name), caps: DEFAULT_LIMITS.question,
  }, job.prompt, { registry, client: modelClient(job), signal, emit() {} }, job.history);
  const { status, answer, usage, messages } = outcome;
  send({ type: "result", status, answer, usage, messages });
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
