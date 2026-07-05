"""Verify deepfake_scoring.score_audio() against the generated demo clips (no NAT runtime)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from anvesha_phase1.deepfake_scoring import score_audio  # noqa: E402

AUDIO_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "audio_samples")


def main():
    clips = [f for f in os.listdir(AUDIO_DIR) if f.endswith(".wav")]
    assert clips, f"No .wav clips found in {AUDIO_DIR} — run scripts/generate_deepfake_audio_samples.py first."

    for filename in sorted(clips):
        score, rationale = score_audio(os.path.join(AUDIO_DIR, filename))
        assert 0.0 <= score <= 1.0, f"{filename}: score {score} out of range"
        assert "Demo-tier heuristic" in rationale, f"{filename}: rationale missing disclaimer"
        print(f"[{filename}] score={score} rationale={rationale}")

    print("ALL DEEPFAKE SCORING CHECKS PASSED")


if __name__ == "__main__":
    main()
