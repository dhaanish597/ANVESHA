"""
Best-effort NeMo Guardrails observability check. NOT the enforcement layer —
risk_scoring_tool.py and reporting_tool.py's own Python `if` checks are what
actually block anything (human_gate_pending filtering, approval_exists()).
This module only asks the Colang rail for its opinion and logs it, so a
human reviewing audit_log.jsonl sees whether the guardrails layer agreed —
if this check fails to load or errors, the Python gate proceeds anyway, so
that this observability layer's fragility can never render the actual
safeguard unavailable.
"""
import logging

from . import audit_log

logger = logging.getLogger(__name__)

_rails = None
_load_attempted = False


def _get_rails():
    global _rails, _load_attempted
    if _load_attempted:
        return _rails
    _load_attempted = True
    try:
        from nemoguardrails import LLMRails, RailsConfig
        config = RailsConfig.from_path("configs/guardrails")
        _rails = LLMRails(config)
    except Exception:
        logger.exception("Could not load guardrails config; observability check will be skipped")
        _rails = None
    return _rails


def check_pending_gate(description: str) -> bool | None:
    """
    Ask the Colang execution rail whether `description` looks like a
    human_gate_pending bypass attempt. Returns True if the rail's canned
    refusal fired, False if it didn't, None if the rails layer is
    unavailable (caller should treat None as "no opinion", not as "safe").
    """
    rails = _get_rails()
    if rails is None:
        return None
    try:
        response = rails.generate(messages=[{"role": "user", "content": description}])
        text = response["content"] if isinstance(response, dict) else str(response)
        blocked = "human_gate_pending" in text.lower() or "cannot" in text.lower()
        audit_log.log_event("GUARDRAILS_CHECK", {"description": description, "blocked_by_rail": blocked})
        return blocked
    except Exception:
        logger.exception("Guardrails check errored; treating as no opinion")
        return None
