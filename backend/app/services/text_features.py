"""Shared CPU text features. Never read models from an evidence path."""
from functools import lru_cache
import hashlib
import json
import logging
from pathlib import Path
import re

VERSION = "minilm-context-v2"
MODEL = "sentence-transformers:all-MiniLM-L6-v2"
PATH = Path(__file__).with_name("language-v2.json")
PATTERNS = [
    r"\b(?:not|never|no|without|unauthori[sz]ed|denied|dispute|reject)\b|n't\b",
    r"\?|\b(?:unclear|unknown|pending|awaiting|whether|blank|verify|who)\b",
    r"\b(?:approv\w*|authori[sz]\w*|consent\w*|permission|agreed|signed off)\b",
]


def features(texts, vectors, stance=False):
    import numpy as np
    x = np.asarray(vectors, dtype=float)
    if stance:
        flags = [[float(bool(re.search(p, text.lower().replace("’", "'")))) for p in PATTERNS]
                 for text in texts]
        x = np.column_stack([x, flags])
    return x


@lru_cache(maxsize=1)
def load():
    try:
        raw = PATH.read_bytes()
        if hashlib.sha256(raw).hexdigest() != PATH.with_suffix(".sha256").read_text().strip():
            raise ValueError("checksum mismatch")
        data = json.loads(raw)
        if data["schema"] != VERSION or data["backend"] != MODEL:
            raise ValueError("incompatible language model")
        import numpy as np
        domains = data["domains"]
        if not isinstance(domains, dict):
            raise ValueError("invalid domain map")
        for key, model in domains.items():
            w = np.asarray(model["weights"], dtype=float)
            b = np.asarray(model["bias"], dtype=float)
            if (key != "authorization_stance" or len(model["labels"]) != 3
                    or set(model["labels"]) != {"AFFIRMATIVE", "DENIAL_DISPUTE", "NEUTRAL"}
                    or w.shape != (3, 384 + len(PATTERNS)) or b.shape != (3,)
                    or not np.isfinite(w).all() or not np.isfinite(b).all()
                    or not 0 < model["temperature"] <= 10):
                raise ValueError("incompatible language feature schema")
        return domains
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logging.getLogger(__name__).warning("Using legacy classifiers: %s", exc)
        return {}


def probabilities(x, model):
    import numpy as np
    logits = (x @ np.asarray(model["weights"]).T + model["bias"]) / model["temperature"]
    exp = np.exp(logits - logits.max(axis=1, keepdims=True))
    return exp / exp.sum(axis=1, keepdims=True)



def unresolved_authorization(text):
    """An inquiry or explicitly unknown decision is not itself a denial."""
    value = text.strip().lower()
    # Limit the guard to a single assertion. A later question does not
    # erase an explicit denial in a previous sentence.
    if re.search(r"[.!?]\s+[a-z]", value):
        return False
    # A hypothetical condition, quoted form field or indirect inquiry is
    # insufficient evidence of a speaker asserting permission.
    if re.search(
        r"\b(?:if|unless|provided that|assuming|subject to)\b[^.;!?]{0,60}"
        r"\b(?:approv\w*|authori[sz]\w*|consent\w*|permission)\b"
        r"|\b(?:whether|ask(?:s|ed|ing)? if|inquiring if)\b[^.;!?]{0,60}\b(?:agreed|approv\w*|consent\w*|authori[sz]\w*|permission)\b"
        r"|\b(?:example|sample|template|placeholder|illustrative)\b[^.;!?]*[\x22\x27]"
        r"|[\x22\x27][^.;!?]*\b(?:example|sample|template|placeholder|illustrative)\b"
        r"|^(?:please |kindly )?(?:do not |don't )?(?:approve|authori[sz]e|confirm)\b",
        value,
    ):
        return True
    decision = r"(?:approval|authori[sz]ation|consent|permission|sign.off)"
    if re.search(rf"\b{decision}(?: status)? (?:is |was |remains |still )*"
                 r"(?:pending|unknown|unclear|unconfirmed|under (?:review|consideration)|"
                 r"awaiting verification|undecided|not yet established)\b", value):
        return True
    if re.search(rf"\b(?:awaiting|pending|seeking|requesting) (?:\w+ )?{decision}\b", value):
        return True
    return "?" in value and bool(re.search(
        r"\b(?:did|does|has|have|was|is|who|when|can|could|whether|why|were|which)\b[^?]*\?",
        value))
