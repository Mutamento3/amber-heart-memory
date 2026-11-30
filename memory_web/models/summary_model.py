"""Configured summary role sharing the public text-completion transport."""

from .completion_model import ConfiguredCompletionModel, CompletionModelError as SummaryModelError


class SummaryModel(ConfiguredCompletionModel):
    attempts_per_model = 2

    def __init__(self, settings, *, transport=None, model_config=None):
        super().__init__(settings, "summary", transport=transport, model_config=model_config)

    async def summarize(self, prompt, material):
        return await self.complete(prompt, material)
