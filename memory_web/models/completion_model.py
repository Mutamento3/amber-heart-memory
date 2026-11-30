"""Web model targets with the core completion transport."""

from memory_core.models.completion_model import CompletionModel, CompletionModelError

from .role_config import role_reader


class ConfiguredCompletionModel(CompletionModel):
    def __init__(self, settings, role, *, model_config=None, transport=None):
        super().__init__(role=role, timeout=getattr(settings, role + "_timeout_seconds"), transport=transport)
        self.read_roles = role_reader(settings, role, model_config)

    def targets(self):
        return tuple((role.base_url, role.api_key, role.model)
            for role in dict.fromkeys(self.read_roles()) if role.configured)
