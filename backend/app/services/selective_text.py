"""Conservative second opinion for known classes and unsupported inputs."""
from functools import lru_cache
import hashlib
import json
import logging
from pathlib import Path

from app.services.text_features import MODEL

VERSION = "selective-minilm-v3"
PATH = Path(__file__).with_name("selective-v3.json")
UNKNOWN = {"chronotrace_category": "GENERAL", "workflow_stage": "UNKNOWN",
           "nl_search_intent": "UNKNOWN"}


def combine(domain, labels, legacy, x, model):
    import numpy as np
    from app.services.text_features import probabilities

    alt = probabilities(x, model)
    # Keep original scores on established decisions. Abstain only when the
    # alternative places most of its mass on the unsupported-input class.
    fallback = UNKNOWN[domain]
    extra = model["labels"].index(fallback)
    known = alt[:, [model["labels"].index(label) for label in labels]]
    base = np.asarray(legacy)
    weak = base.max(axis=1) < model["switch"]
    adjusted = np.where(weak[:, None], .65 * known + .35 * base, base)
    adjusted /= adjusted.sum(axis=1, keepdims=True)
    abstain = alt[:, extra] >= model["abstain"]
    if domain == "nl_search_intent":
        nearest = (x @ np.asarray(model["support"]).T).argmax(axis=1)
        abstain &= np.asarray(model["unsupported"], dtype=bool)[nearest]
    return np.column_stack([np.where(abstain[:, None], known, adjusted),
                            np.where(abstain, alt[:, extra], 0.)])


@lru_cache(maxsize=1)
def load():
    try:
        import numpy as np
        raw = PATH.read_bytes()
        if hashlib.sha256(raw).hexdigest() != PATH.with_suffix(".sha256").read_text().strip():
            raise ValueError("checksum mismatch")
        data = json.loads(raw)
        if data["schema"] != VERSION or data["backend"] != MODEL:
            raise ValueError("schema mismatch")
        for domain, m in data["domains"].items():
            if domain == "nl_search_intent":
                support = np.asarray(m["support"])
                if (support.shape != (len(m["unsupported"]), 384) or not len(support)
                        or not np.isfinite(support).all()):
                    raise ValueError("invalid example vectors")
            n = len(set(m["labels"]))
            if (UNKNOWN[domain] not in m["labels"] or n != len(m["labels"])
                    or np.shape(m["weights"]) != (n, 384) or np.shape(m["bias"]) != (n,)
                    or not np.isfinite(m["weights"]).all() or not np.isfinite(m["bias"]).all()
                    or not .5 <= m["abstain"] <= 1 or not 0 <= m["switch"] <= 1
                    or not 0 < m["temperature"] <= 10):
                raise ValueError("invalid parameters")
        return data["domains"]
    except (OSError, KeyError, ValueError, TypeError, AttributeError) as exc:
        logging.getLogger(__name__).warning("Selective model unavailable: %s", exc)
        return {}
