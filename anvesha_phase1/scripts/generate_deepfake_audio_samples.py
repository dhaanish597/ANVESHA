"""
Generate demo-only synthetic audio clips for synthetic_deepfake_tool.

Both "authentic" and "synthetic" clips below are 100% synthetic
text-to-speech output of a fictional persona reading a fraud-flavored line.
Nothing here is a real person's voice, real or cloned. This script produces
demo INPUT data, not the detector itself (see deepfake_scoring.py) — the two
labels are stand-ins used to exercise the feature-extraction/scoring pipeline
in a repeatable demo, not a claim that one clip is genuinely human-recorded.
"""
import json
import os
import subprocess
import sys

import pyttsx3

LINE = "Hi, this is Alex from finance. Please process the wire transfer today, it's time-sensitive."

OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "audio_samples")

# Two distinct synthesis configurations standing in for "authentic-sounding"
# vs "AI-synthesized-sounding" speech for this demo. Both are pyttsx3 (SAPI5
# on Windows) output; the point is to produce genuinely different prosody so
# the librosa feature extractor in deepfake_scoring.py has real signal to
# work with, not to fabricate a true authentic/fake pair.
STAND_IN_CONFIGS = {
    "standin_authentic": {"rate": 165, "voice_index": 0},
    "standin_synthetic": {"rate": 210, "voice_index": 1},
}
CLIPS_PER_LABEL = 3


def _resolve_voice_id(engine, voice_index: int) -> str:
    voices = engine.getProperty("voices")
    return voices[voice_index % len(voices)].id


def _generate_single_clip(label: str, cfg: dict, i: int, path: str) -> dict:
    """Generate a single audio clip in a subprocess to work around Windows pyttsx3 bug."""
    voice_index = cfg["voice_index"]
    rate = cfg["rate"]

    # Use subprocess to isolate pyttsx3 engine state (Windows SAPI5 hangs on sequential runAndWait())
    code = f"""
import pyttsx3
engine = pyttsx3.init()
voices = engine.getProperty("voices")
voice_id = voices[{voice_index} % len(voices)].id
engine.setProperty("rate", {rate})
engine.setProperty("voice", voice_id)
engine.save_to_file({repr(LINE)}, {repr(path)})
engine.runAndWait()
engine.stop()
"""

    result = subprocess.run(
        [sys.executable, "-c", code],
        timeout=60,
        capture_output=True,
        text=True
    )

    if result.returncode != 0:
        raise RuntimeError(f"Failed to generate {path}: {result.stderr}")

    if not os.path.exists(path):
        raise RuntimeError(f"Audio file not created: {path}")

    return {
        "filename": os.path.basename(path),
        "synthesis_stand_in_label": label,
        "rate": rate,
        "voice_index": voice_index,
    }


def generate() -> list[dict]:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    manifest = []
    for label, cfg in STAND_IN_CONFIGS.items():
        for i in range(1, CLIPS_PER_LABEL + 1):
            filename = f"{label}_{i}.wav"
            path = os.path.join(OUTPUT_DIR, filename)
            entry = _generate_single_clip(label, cfg, i, path)
            manifest.append(entry)

    manifest_path = os.path.join(OUTPUT_DIR, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    return manifest


if __name__ == "__main__":
    entries = generate()
    print(f"Generated {len(entries)} demo audio clips into {OUTPUT_DIR}")
