from dotenv import load_dotenv
import anthropic
import os
from core.logger import Logger

load_dotenv()
logger = Logger()
client = anthropic.Anthropic()
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL")


def send(messages, model=CLAUDE_MODEL, system=None, tools=None, tool_choice=None, stop_sequences=[], max_tokens=1000):
    """
    Send a message to Claude and get a response.

    Args:
        messages: List of message dicts with 'role' and 'content'
        model: Model to use (defaults to CLAUDE_MODEL env var)
        system: Optional system prompt
        tools: List of tools schema
        tool_choice: Whether Claude may use the tools, e.g. {"type": "none"} (Claude decides by default)
        stop_sequences: List of stop sequences
        max_tokens: Maximum tokens in response

    Returns:
        Claude's response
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
        
    if tools:
        params["tools"] = tools

    if tool_choice:
        params["tool_choice"] = tool_choice

    response = client.messages.create(**params)

    # a reply that hits max_tokens is cut off mid-sentence, so make it visible instead of silent
    if response.stop_reason == "max_tokens":
        logger.error(f"response truncated at max_tokens={max_tokens}")

    return response


def chat(messages, **options):
    """Same as send, but returns only the text."""
    response = send(messages, **options)
    
    # Extract text blocks, filtering out thinking blocks
    # Models with extended thinking may return multiple block types:
    # ThinkingBlock (type='thinking') and TextBlock (type='text')
    text_blocks = [
        block.text for block in response.content
        if isinstance(block, anthropic.types.TextBlock)
    ]
    return "".join(text_blocks).strip()