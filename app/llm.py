


class LLMError(RuntimeError):
    """Raised when an LLM request fails."""

class MockLLM:
    """A mock LLM that returns a fixed response."""
    def __init__(self, reply= None):
        self.reply = reply
        self.calls = []
    async def complete(self, prompt, system = None):
        self.calls.append((prompt, system))
        return self.reply if self.reply is not None else (f"[mock] {prompt}")
    