"""Bedrock Converse wrapper. Auth is the Lambda's IAM role; there is no API key anywhere.

Tests pass a fake object with the same `converse()` method.
"""
from . import config


class TransientError(Exception):
    """Retryable failure (throttling, 5xx, timeout). Step Functions retries on this error name."""


class PermanentError(Exception):
    """Do not retry (for example the round cap would be exceeded)."""


_RETRYABLE = {"ThrottlingException", "ServiceUnavailableException", "ModelNotReadyException",
              "InternalServerException", "ModelTimeoutException", "TooManyRequestsException"}


class BedrockLLM:
    """Account quota for this model is 10 requests/minute, so throttling is normal under load:
    botocore 'adaptive' mode rate-limits on the client and retries up to 10 times; if that is still not
    enough, TransientError reaches Step Functions, which retries the whole task with longer backoff."""

    def __init__(self, client=None):
        if client is None:
            import boto3
            from botocore.config import Config
            client = boto3.client("bedrock-runtime", region_name=config.REGION,
                                  config=Config(read_timeout=60, connect_timeout=5,
                                                retries={"max_attempts": 10, "mode": "adaptive"}))
        self.client = client

    def converse(self, system: str, messages: list, tools: list | None = None,
                 tool_choice: str | None = None, max_tokens: int = 600) -> dict:
        kw = {"modelId": config.MODEL_ID, "system": [{"text": system}], "messages": messages,
              "inferenceConfig": {"maxTokens": max_tokens, "temperature": config.TEMPERATURE}}
        if tools:
            tc = {"tools": tools}
            if tool_choice == "any":
                tc["toolChoice"] = {"any": {}}
            elif tool_choice:
                tc["toolChoice"] = {"tool": {"name": tool_choice}}
            kw["toolConfig"] = tc
        try:
            return self.client.converse(**kw)
        except Exception as e:  # map AWS errors to retryable / not
            code = getattr(e, "response", {}).get("Error", {}).get("Code", "")
            if code in _RETRYABLE or type(e).__name__ in ("ReadTimeoutError", "ConnectTimeoutError",
                                                          "EndpointConnectionError"):
                raise TransientError(f"{code or type(e).__name__}: {e}") from e
            raise


def tool_uses(response: dict) -> list[dict]:
    return [c["toolUse"] for c in response["output"]["message"]["content"] if "toolUse" in c]


def text_of(response: dict) -> str:
    return "".join(c.get("text", "") for c in response["output"]["message"]["content"]).strip()


def usage_of(response: dict) -> dict:
    u = response.get("usage", {})
    return {"input_tokens": u.get("inputTokens", 0), "output_tokens": u.get("outputTokens", 0)}


_default = None


def default_llm():
    global _default
    if _default is None:
        _default = BedrockLLM()
    return _default
