"""The language model behind the agents, chosen by MODEL_PROVIDER.

local     any OpenAI-compatible endpoint: llama.cpp, Docker Model Runner, Ollama, vLLM (MODEL_URL, MODEL_ID)
bedrock   Amazon Bedrock with the usual AWS credentials (MODEL_ID, AWS_REGION)
"""

from __future__ import annotations

from strands.models import Model

from searchops.settings import settings

MAX_TOKENS = 500


def _local_model(**options) -> Model:
    from strands.models.openai import OpenAIModel

    class LocalModel(OpenAIModel):
        """Asks for a tool call on every turn. Each agent's report is itself a tool, so this only cuts
        the prose between calls, which small models are slow to write and easily led astray by."""

        @classmethod
        def _format_request_tool_choice(cls, tool_choice):
            return {"tool_choice": "required"}

    return LocalModel(**options)


def create_model() -> Model:
    config = settings()
    if config.model_provider == "local":
        return _local_model(
            client_args={
                "base_url": f"{config.model_url}/v1",
                "api_key": "not-needed",
                "timeout": 600,
                "max_retries": 1,
            },
            model_id=config.model_id or "local",
            params={"temperature": 0.0, "max_tokens": MAX_TOKENS, "seed": 7, "parallel_tool_calls": False},
        )
    if config.model_provider == "bedrock":
        from strands.models import BedrockModel

        if not config.model_id:
            raise RuntimeError("set MODEL_ID to a Bedrock model or inference profile id")
        return BedrockModel(model_id=config.model_id, temperature=0.0, max_tokens=1500)
    raise RuntimeError(f"unknown MODEL_PROVIDER {config.model_provider!r}: use local or bedrock")
