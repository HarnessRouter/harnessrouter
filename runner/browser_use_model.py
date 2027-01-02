"""Browser Use's per-turn Chat Completions model. Import SDKs only in the driver's venv."""
import os
import re
from contextlib import asynccontextmanager


def _validate_route(base: str, token: str, model: str) -> None:
    # server._hermes_relay_route returns exactly this origin and a single-turn bearer.
    # Never let a missing argument select an SDK default, including a vendor gateway.
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/v1", base or "")
    if not match or int(match[1]) > 65535:
        raise ValueError("Browser Use requires the runner's loopback relay")
    if not re.fullmatch(r"hr-relay-[0-9a-f]{32}", token or ""):
        raise ValueError("Browser Use requires a turn token")
    if not model or not model.strip() or model != model.strip() or not model.isprintable():
        raise ValueError("Browser Use requires a selected model")


def _prepare_driver() -> None:
    # The driver is a dedicated child process. Set these before importing Agent,
    # whose config otherwise loads .env from the workspace or a parent.
    os.environ.update(PYTHON_DOTENV_DISABLED="1", ANONYMIZED_TELEMETRY="false", BH_TELEMETRY="0")
    if any(key.startswith("OPENAI_") or key == "BROWSER_USE_API_KEY" for key in os.environ):
        raise ValueError("Browser Use requires a clean driver environment")


@asynccontextmanager
async def turn_model(base: str, token: str, model: str):
    """Pass the yielded model to Agent(llm=...) for this turn, including its judge."""
    _validate_route(base, token, model)
    _prepare_driver()

    import httpx2
    from browser_use.llm import compatible_profile
    from openai import AsyncOpenAI
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai import OpenAIProvider

    # No inherited HTTP proxy, redirect to a different origin, or SDK-level retry.
    async with httpx2.AsyncClient(trust_env=False, follow_redirects=False) as http:
        client = AsyncOpenAI(base_url=base, api_key=token, http_client=http, max_retries=0)
        yield OpenAIChatModel(model, provider=OpenAIProvider(openai_client=client),
                              profile=compatible_profile())
