"""Configured diary role, never a private model client or implicit fake."""

from .completion_model import ConfiguredCompletionModel, CompletionModelError as DiaryModelError

REFUSAL_MARKERS = ("无法给到", "无法提供", "无法生成", "无法为您", "I cannot", "I'm unable")
MIN_DIARY_LENGTH = 100


class DiaryModel(ConfiguredCompletionModel):
    def __init__(self, settings, *, transport=None, model_config=None):
        super().__init__(settings, "diary", transport=transport, model_config=model_config)

    def validate_content(self, content):
        if len(content) < MIN_DIARY_LENGTH or any(marker in content for marker in REFUSAL_MARKERS):
            raise DiaryModelError("invalid_diary_content")

    async def generate(self, prompt, material):
        return await self.complete(prompt, material)
