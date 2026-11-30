"""Explicit secretary model role using the existing completion transport."""

from urllib.parse import urlsplit

from .completion_model import ConfiguredCompletionModel


class RecentNoteTidyModel(ConfiguredCompletionModel):
    def __init__(self, settings, *, transport=None, model_config=None):
        super().__init__(settings, "recent_notes_tidy", transport=transport, model_config=model_config)

    def options_for(self, endpoint):
        host = urlsplit(endpoint or '').hostname
        options = dict(max_tokens=32000)
        if host == 'openrouter.ai':
            options['reasoning'] = {'effort': 'medium'}
        elif host == 'api.deepseek.com':
            options.update(thinking={'type': 'enabled'}, reasoning_effort='medium')
        elif host in ('api.siliconflow.cn', 'api.siliconflow.com'):
            options.update(enable_thinking=True, reasoning_effort='medium')
        elif host == 'api.openai.com':
            options.pop('max_tokens')
            options.update(max_completion_tokens=32000, reasoning_effort='medium')
        return options

    @property
    def configured(self):
        return bool(self.targets())

    async def generate(self, prompt, material):
        return await self.complete(prompt, material)
