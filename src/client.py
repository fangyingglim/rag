from dotenv import load_dotenv
import anthropic
import os
from logger import Logger

load_dotenv()
logger = Logger()
client = anthropic.Anthropic()
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL")


def chat(messages, model=CLAUDE_MODEL, system=None, stop_sequences=[], max_tokens=1000, temperature=None):
    """
    Send a message to Claude and get a response.

    Args:
        messages: List of message dicts with 'role' and 'content'
        model: Model to use (defaults to CLAUDE_MODEL env var)
        system: Optional system prompt
        stop_sequences: List of stop sequences
        max_tokens: Maximum tokens in response

    Returns:
        The text content of Claude's response (filters out thinking blocks)
    """
    params = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": messages,
    }

    if stop_sequences:
        params["stop_sequences"] = stop_sequences

    if system:
        params["system"] = system

    response = client.messages.create(**params)

    # a reply that hits max_tokens is cut off mid-sentence, so make it visible instead of silent
    if response.stop_reason == "max_tokens":
        logger.error(f"response truncated at max_tokens={max_tokens}")

    # Extract text blocks, filtering out thinking blocks
    # Models with extended thinking may return multiple block types:
    # ThinkingBlock (type='thinking') and TextBlock (type='text')
    text_blocks = [
        block.text for block in response.content
        if isinstance(block, anthropic.types.TextBlock)
    ]

    return "".join(text_blocks).strip()


def add_user_message(messages: list, text: str) -> list:
    """Add a user message to the conversation."""
    messages.append({"role": "user", "content": text})
    return messages


def add_assistant_message(messages: list, text: str) -> list:
    """Add an assistant message to the conversation."""
    messages.append({"role": "assistant", "content": text})
    return messages