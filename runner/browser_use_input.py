"""Browser Use's built-in UHP question. The gateway owns the pending request and answer."""
import json
import uuid

import ask_user_mcp as ask

SHOWN = "mcp__harnessrouter__ask_user"


def enabled(job):
    disabled = job["tools_disabled"]
    return (job.get("input_requests") is True and not job.get("autonomous")
            and ask.TOOL_NAME not in disabled and SHOWN not in disabled)


def question_tool():
    from pydantic_ai import CallDeferred, Tool

    async def request(ctx, /, **arguments):
        # Don't accept a question alongside actions that could run after the pause.
        calls = [p for p in ctx.messages[-1].parts if p.part_kind == "tool-call"]
        if len(calls) != 1 or calls[0].tool_name != ask.TOOL_NAME:
            return {"ok": False, "text": "Call ask_user alone, without any other tools."}
        question, why = ask.validate_request(arguments)
        if question is None:
            return {"ok": False, "text": why}
        raise CallDeferred(metadata={"request": question})

    return Tool.from_schema(request, ask.TOOL_NAME, ask.DESCRIPTION, ask.INPUT_SCHEMA,
                            takes_ctx=True, sequential=True)


def pending(output):
    from pydantic_ai import DeferredToolRequests

    if not isinstance(output, DeferredToolRequests):
        return None
    if len(output.calls) != 1 or output.approvals:
        raise ValueError("Expected one deferred question")
    call, = output.calls
    if call.tool_name != ask.TOOL_NAME:
        raise ValueError("Unexpected deferred tool")
    question = ask.check_reported(output.metadata[call.tool_call_id]["request"])
    if question is None:
        raise ValueError("Invalid deferred question")
    return question


def incomplete(sid, question, emit):
    # Emit only after saving the continuation.

    cid = uuid.uuid4().hex
    emit({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": cid, "name": SHOWN, "input": question}]}})
    emit({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": cid, "is_error": False,
         "content": json.dumps({"status": "input_required"})}]}})
    return {"type": "result", "subtype": "incomplete", "reason": "input_required",
            "session_id": sid, "input_request": question, "result": "", "usage": {}, "is_error": False}
