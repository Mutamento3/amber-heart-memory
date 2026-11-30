"""Optional nightly receipt judge; no model is selected automatically."""

from memory_core.models.completion_model import CompletionModel, CompletionModelError, no_thinking_options
from .extraction_model import safe_usage
from .role_config import role_reader


class ReceiptJudgeModel:
    def __init__(self, settings, *, transport=None, model_config=None):
        self.read_roles = role_reader(settings, "receipt_judge", model_config)
        self.transport = transport
        self.timeout = settings.receipt_judge_timeout_seconds

    @property
    def configured(self):
        role, _ = self.read_roles()
        return role.configured

    def judge(self, prompt, material, record):
        role, _ = self.read_roles()
        options = dict(max_tokens=2000, temperature=0, **no_thinking_options(role.base_url))
        try:
            result = CompletionModel(endpoint=role.base_url, key=role.api_key,
                model=role.model, role="receipt_judge", transport=self.transport,
                timeout=self.timeout, request_options=options).complete_sync(prompt, material)
        except Exception as exc:
            record(dict(stage="receipt_judge", model=role.model, state="failed",
                usage=safe_usage(getattr(exc, "usage", None)),
                code=exc.code if isinstance(exc, CompletionModelError) else "receipt_judge_call_failed"))
            raise
        record(dict(stage="receipt_judge", model=result["model"], state="succeeded",
            usage=safe_usage(result["usage"])))
        return result
