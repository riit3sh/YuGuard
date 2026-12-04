"""Writes a simulated stream to disk: ``frames.jsonl`` (input, contains synthetic raw PII on purpose)
and ``labels.jsonl`` (ground truth per call, no PII). Raw PII values are never written anywhere else.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

import msgspec

from yuguard.core.policy import Policy
from yuguard.sim.generator import CallLabel, Oracle, SimCall
from yuguard.sim.pack import load_pack
from yuguard.sim.stream import StreamStats, label_line, stream_lines

FRAMES_FILE: Final = "frames.jsonl"
LABELS_FILE: Final = "labels.jsonl"
_WRITE_BUFFER: Final = 1 << 20


class SimResult(msgspec.Struct, frozen=True, kw_only=True):
    pack: str
    seed: int
    calls: int
    frames: int
    lines: int
    duplicates: int
    malformed: int
    max_in_flight: int


def simulate_to(out_dir: Path, pack_name: str, seed: int, n_calls: int, policy: Policy) -> SimResult:
    out_dir.mkdir(parents=True, exist_ok=True)
    pack = load_pack(pack_name)
    labels: list[CallLabel] = []

    def keep(call: SimCall) -> None:
        labels.append(call.label)

    stats = StreamStats()
    with (out_dir / FRAMES_FILE).open("wb", buffering=_WRITE_BUFFER) as fh:
        for line in stream_lines(pack, Oracle(policy), seed, n_calls, on_call=keep, stats=stats):
            fh.write(line + b"\n")
    labels.sort(key=lambda lab: lab.call_id)
    (out_dir / LABELS_FILE).write_bytes(b"".join(label_line(lab) + b"\n" for lab in labels))
    return SimResult(
        pack=pack_name,
        seed=seed,
        calls=stats.calls,
        frames=stats.frames,
        lines=stats.lines,
        duplicates=stats.duplicates,
        malformed=stats.malformed,
        max_in_flight=stats.max_in_flight,
    )


def read_labels(path: Path) -> list[CallLabel]:
    decoder = msgspec.json.Decoder(CallLabel)
    with path.open("rb") as fh:
        return [decoder.decode(line) for line in fh if line.strip()]
