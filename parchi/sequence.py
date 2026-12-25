"""A small GRU that knows which step usually comes next.

Trained with PyTorch, run with NumPy, so the guard itself does not need PyTorch.
"""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path

import numpy as np


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


WORST_FIRST = ("none", "seen", "listed", "own")


def step_name(
    endpoint: str, ok: bool, write: bool, slips: list[str], verdict: str | None, evidence: bool = True
) -> str:
    """One step as the model sees it: the endpoint, whether it worked, and how the person came by the ID.

    A reply says whose data it holds only after a read, so writes carry the slip alone.
    """
    step = f"{endpoint} {'ok' if ok else 'fail'}"
    if not (evidence and slips):
        return step
    slip = min(slips, key=WORST_FIRST.index)
    if slip == "own":
        return step + " +own"
    return step + (f" +{slip}" if write or not ok else f" +{slip}:{verdict or 'none'}")


class SequenceModel:
    def __init__(self, arrays: dict[str, np.ndarray]) -> None:
        self.vocab = {str(name): i for i, name in enumerate(arrays["vocab"])}
        self.threshold = float(arrays["threshold"])
        # Whether steps carry relationship evidence, or only the endpoint and its result.
        self.evidence = bool(arrays["evidence"]) if "evidence" in arrays else False
        self._plain = {name.split(" +")[0] for name in self.vocab}
        self._e = arrays["embed"]
        self._wi, self._wh = arrays["w_input"], arrays["w_hidden"]
        self._bi, self._bh = arrays["b_input"], arrays["b_hidden"]
        self._out, self._bout = arrays["w_out"], arrays["b_out"]
        self._size = self._wh.shape[1]
        self._cache: OrderedDict[str, tuple[int, np.ndarray]] = OrderedDict()

    @classmethod
    def load(cls, folder: str) -> SequenceModel | None:
        path = Path(folder) / "sequence.npz"
        if not path.exists():
            return None
        with np.load(path, allow_pickle=False) as data:
            return cls(dict(data))

    def _step(self, token: int, h: np.ndarray) -> np.ndarray:
        gi = self._wi @ self._e[token] + self._bi
        gh = self._wh @ h + self._bh
        n = self._size
        reset = _sigmoid(gi[:n] + gh[:n])
        update = _sigmoid(gi[n : 2 * n] + gh[n : 2 * n])
        fresh = np.tanh(gi[2 * n :] + reset * gh[2 * n :])
        return (1 - update) * fresh + update * h

    def token(self, event: str) -> int:
        return self.vocab.get(event, 0)

    def knows(self, event: str) -> bool:
        """New endpoints are not suspicious. A known one reached in a way nobody normally does, is."""
        return event.split(" +")[0] in self._plain

    def surprise(self, session: str, role: str, position: int, history: list[str], event: str) -> float:
        """How unexpected this step is, in nats. `position` counts earlier steps in the session."""
        cached = self._cache.get(session)
        if cached and cached[0] == position:
            h = cached[1]
        else:
            h = self._step(self.token("role:" + role), np.zeros(self._size))
            for past in history:
                h = self._step(self.token(past), h)
        logits = self._out @ h + self._bout
        logits = logits - logits.max()
        token = self.token(event)
        score = float(np.log(np.exp(logits).sum()) - logits[token])
        self._cache[session] = (position + 1, self._step(token, h))
        self._cache.move_to_end(session)
        if len(self._cache) > 20_000:
            self._cache.popitem(last=False)
        return score
