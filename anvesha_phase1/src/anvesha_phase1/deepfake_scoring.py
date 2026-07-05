"""
Demo-tier synthetic-speech signal scorer.

SCOPE, STATED PLAINLY: this is a hackathon demo detector, not a production
claim. It computes 3 interpretable librosa features and applies fixed,
literal thresholds chosen by inspecting this project's own demo clips
(see scripts/generate_deepfake_audio_samples.py) — it has NOT been validated
against any real-world authentic/deepfake audio corpus, and its
authenticity_score should not be read as a calibrated probability of
anything. The `rationale` string says this explicitly so the score is never
presented as more confident than it is. A real, self-hostable detection
model can replace the body of score_audio() later without any caller change
— it is the only function this module exports.
"""
import librosa
import numpy as np

# Chosen by generating this project's own demo clips and inspecting their
# feature values (see scripts/generate_deepfake_audio_samples.py) — a
# judgment call, not a value derived from any external validated corpus.
SPECTRAL_FLATNESS_THRESHOLD = 0.15   # higher = more noise-like/synthetic-sounding spectrum
PITCH_JITTER_THRESHOLD = 0.35        # higher coefficient of variation in f0 = less natural pitch contour
HNR_PROXY_THRESHOLD = 0.55           # lower harmonic energy ratio = more synthetic-sounding buzz/noise

DISCLAIMER = (
    "Demo-tier heuristic on 3 hand-picked features with literal thresholds, not a validated "
    "authenticity classifier — treat this score as a discussion prompt for a human analyst, not a verdict."
)


def _spectral_flatness(y: np.ndarray) -> float:
    return float(np.mean(librosa.feature.spectral_flatness(y=y)))


def _pitch_jitter(y: np.ndarray, sr: int) -> float:
    f0, voiced_flag, _ = librosa.pyin(y, fmin=librosa.note_to_hz("C2"), fmax=librosa.note_to_hz("C7"), sr=sr)
    voiced = f0[voiced_flag & ~np.isnan(f0)] if f0 is not None else np.array([])
    if voiced.size < 2:
        return 0.0
    return float(np.std(voiced) / np.mean(voiced))


def _harmonic_ratio_proxy(y: np.ndarray) -> float:
    harmonic, percussive = librosa.effects.hpss(y)
    harmonic_energy = float(np.sum(harmonic ** 2))
    total_energy = float(np.sum(y ** 2)) or 1e-9
    return harmonic_energy / total_energy


def score_audio(path: str) -> tuple[float, str]:
    """
    Score a single audio clip's synthetic-speech signal strength.

    Returns (authenticity_score, rationale). authenticity_score is in
    [0.0, 1.0] where LOWER means more signals suggestive of synthetic
    speech were found (never a bare true/false). rationale names which
    specific feature(s) crossed their threshold and the measured values,
    plus the standing disclaimer about this being a demo-tier heuristic.
    """
    y, sr = librosa.load(path, sr=None, mono=True)

    flatness = _spectral_flatness(y)
    jitter = _pitch_jitter(y, sr)
    harmonic_ratio = _harmonic_ratio_proxy(y)

    signals = []
    if flatness > SPECTRAL_FLATNESS_THRESHOLD:
        signals.append(f"spectral flatness {flatness:.3f} > {SPECTRAL_FLATNESS_THRESHOLD} (noise-like spectrum)")
    if jitter > PITCH_JITTER_THRESHOLD:
        signals.append(f"pitch jitter {jitter:.3f} > {PITCH_JITTER_THRESHOLD} (unnatural pitch variance)")
    if harmonic_ratio < HNR_PROXY_THRESHOLD:
        signals.append(f"harmonic energy ratio {harmonic_ratio:.3f} < {HNR_PROXY_THRESHOLD} (low harmonic-to-noise)")

    authenticity_score = round(1.0 - (len(signals) / 3.0), 2)

    if signals:
        rationale = "Signals suggesting synthetic speech: " + "; ".join(signals) + f". {DISCLAIMER}"
    else:
        rationale = f"No configured signal crossed its threshold (flatness={flatness:.3f}, jitter={jitter:.3f}, harmonic_ratio={harmonic_ratio:.3f}). {DISCLAIMER}"

    return authenticity_score, rationale
