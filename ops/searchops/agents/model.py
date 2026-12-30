"""The language model behind the agents, chosen by MODEL_PROVIDER.

local     any OpenAI-compatible endpoint: llama.cpp, Docker Model Runner, Ollama, vLLM (MODEL_URL, MODEL_ID)
bedrock   Amazon Bedrock with the usual AWS credentials (MODEL_ID, AWS_REGION)
"""

from __future__ import annotations

from strands.models import Model

from searchops.settings import settings

MAX_TOKENS = 500


def create_model(report: str | None = None, at_least: int = 0, at_most: int = 8, closing: str = "") -> Model:
    """The arguments describe the agent's budget. Only the local adapter needs them, larger models follow the prompt."""
    config = settings()
    if config.model_provider == "local":
        from searchops.agents.local_model import OneCallModel

        return OneCallModel(
            report=report,
            at_least=at_least,
            at_most=at_most,
            closing=closing,
            client_args={
                "base_url": f"{config.model_url}/v1",
                "api_key": "not-needed",
                "timeout": 600,
                "max_retries": 1,
            },
            model_id=config.model_id or "local",
            params={"temperature": 0.0, "max_tokens": MAX_TOKENS, "seed": 7},
        )
    if config.model_provider == "bedrock":
        from strands.models import BedrockModel

        if not config.model_id:
            raise RuntimeError("set MODEL_ID to a Bedrock model or inference profile id")
        return BedrockModel(model_id=config.model_id, temperature=0.0, max_tokens=1500)
    raise RuntimeError(f"unknown MODEL_PROVIDER {config.model_provider!r}: use local or bedrock")
