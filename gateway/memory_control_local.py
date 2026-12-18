"""This gateway's seam for the memory control plane (memory_control): each tool stands on the same function its REST
route answers with, under the caller's own key and in its own workspace.

Nothing here decides access by itself. The caller is the key's principal, exactly as a route resolves it, and every
reach rule is memory_plane's, exactly as the route applies it: what the key may not reach is refused by the same
check, in the same codes. A gateway that serves the control plane builds one of these per call; a test builds one
over the same app its routes are driven through, and compares the two answers.
"""
from __future__ import annotations

import memory_control as mc
import memory_plane as mp
import memory_routes as routes


class Local:
    """memory_control's Seam on this gateway's own plane: the caller is the key's principal, acting in one workspace.

    `harness_memories(hid)` is this gateway's answer to GET /v1/harnesses/{hid}/memories for the same caller (app.py
    binds its own route function); without it the tool is refused as unsupported, never guessed.
    """

    def __init__(self, org: str, caller: dict, workspace: str, harness_memories=None):
        self.org, self.caller, self.workspace = org, caller, workspace or "default"
        self._pr = mp.placed(routes.principals_of(caller), self.workspace)
        self._harness_memories = harness_memories

    async def _answering(self, fn, *a, **kw):
        """The route's answer, or its refusal in the chapter's own code: a MemoryError is what a route turns into its
        error envelope, and what the tools' seam is refused with."""
        try:
            return await fn(*a, **kw)
        except mp.MemoryError as e:
            raise mc.Refused(e.code, e.message) from None

    async def memories(self, query: dict) -> dict:
        return await self._answering(routes.memories_out, self.org, self.caller, self._pr, **query)

    async def memory(self, mid: str) -> dict:
        return await self._answering(routes.memory_out, self.org, self.caller, self._pr, mid)

    async def providers(self) -> dict:
        return await self._answering(routes.providers_out, self.org, self.workspace)

    async def types(self) -> dict:
        return await self._answering(routes.types_out)

    async def schema(self, mid: str) -> dict:
        return await self._answering(routes.schema_out, self.org, self._pr, mid)

    async def grants(self, mid: str) -> dict:
        return await self._answering(routes.grants_out, self.org, self._pr, mid)

    async def harness_memories(self, hid: str) -> dict:
        if self._harness_memories is None:
            raise mc.Refused("memory_unsupported", "This gateway does not serve harness memories.")
        return await self._answering(self._harness_memories, hid)
