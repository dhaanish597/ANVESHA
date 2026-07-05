import logging
import os

from pydantic import Field

from nat.plugin_api import Builder
from nat.plugin_api import FunctionBaseConfig
from nat.plugin_api import FunctionInfo
from nat.plugin_api import LLMFrameworkEnum
from nat.plugin_api import register_function

from . import audit_log
from .deepfake_scoring import score_audio

logger = logging.getLogger(__name__)


class SyntheticDeepfakeToolConfig(FunctionBaseConfig, name="synthetic_deepfake_tool"):
    """
    Configuration for the synthetic-speech demo detector. Demo-tier only —
    see deepfake_scoring.py's module docstring for the honesty disclaimer.
    """
    audio_dir: str = Field(default="data/audio_samples", description="Directory containing demo audio clips.")


async def _score_clip(audio_dir: str, clip_filename: str) -> str:
    path = os.path.join(audio_dir, clip_filename)
    if not os.path.exists(path):
        return f"Error: no audio clip found at {path}. Run scripts/generate_deepfake_audio_samples.py first."

    score, rationale = score_audio(path)
    audit_log.log_event("DEEPFAKE_SCORE", {"clip_filename": clip_filename, "authenticity_score": score})
    return f"[{clip_filename}] authenticity_score={score} — {rationale}"


@register_function(config_type=SyntheticDeepfakeToolConfig, framework_wrappers=[LLMFrameworkEnum.LANGCHAIN])
async def synthetic_deepfake_tool_function(config: SyntheticDeepfakeToolConfig, builder: Builder):

    async def _synthetic_deepfake_tool(clip_filename: str) -> str:
        """
        Score a single fraud-style demo audio clip for synthetic-speech
        signal strength — a demo-tier heuristic, NOT a validated
        authenticity classifier (see the returned rationale's disclaimer).

        What it does: extracts 3 interpretable librosa features (spectral
        flatness, pitch jitter, harmonic-to-noise ratio proxy) from the clip
        and reports which ones crossed a fixed threshold.

        Argument: `clip_filename` is the filename of a clip already present
        in the configured audio_dir (e.g. "standin_synthetic_1.wav").

        Return value: a line with the clip's authenticity_score (0.0-1.0,
        lower means more synthetic-speech signals found) and a rationale
        naming the specific feature(s) that drove it, always including a
        disclaimer that this is a demo-tier heuristic, not a verdict.

        Use this tool to screen a suspicious fraud-style voice recording
        (e.g. a purported "CEO wire transfer authorization" call) — never
        for content in the child-protection domain, which this tool is not
        scoped for.
        """
        return await _score_clip(config.audio_dir, clip_filename)

    yield FunctionInfo.from_fn(
        _synthetic_deepfake_tool,
        description=(
            "Scores a fraud-style demo audio clip for synthetic-speech signal strength using 3 interpretable "
            "librosa features and fixed thresholds — a demo-tier heuristic, not a validated classifier."
        ),
    )
