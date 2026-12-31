"""The language model behind the agents, chosen by MODEL_PROVIDER.

local     any OpenAI-compatible endpoint: llama.cpp, Docker Model Runner, Ollama, vLLM (MODEL_URL, MODEL_ID)
bedrock   Amazon Bedrock with the usual AWS credentials (MODEL_ID, AWS_REGION)
"""

from __future__ import annotations

from typing import Any

from strands.models import Model

from searchops.settings import settings

MAX_TOKENS = 500


def create_model(**budget: Any) -> Model:
    """The budget is described in local_model.py. Only the local adapter needs it, larger models follow the prompt."""
    config = settings()
    if config.model_provider == "local":
        from searchops.agents.local_model import OneCallModel

        return OneCallModel(
            **budget,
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
