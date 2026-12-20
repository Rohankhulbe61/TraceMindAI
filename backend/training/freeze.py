"""Freeze legacy baselines for CPU inference, no pickle."""
import hashlib
import json
from pathlib import Path
import sklearn
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler
from sklearn.feature_extraction.text import TfidfVectorizer
from app.services import ai_models as ai


def linear(model):
    return dict(weights=model.coef_.tolist(), bias=model.intercept_.tolist(),
                classes=model.classes_.tolist())


def build():
    # Feature vector: [char_ngram_sim, token_jaccard, initial_match, context_sem_sim, shared_record_norm, cross_source]
    X_train = [
        [0.95, 1.00, 0.0, 0.72, 0.5, 1.0],  # Exact surface variant across files
        [0.64, 0.50, 1.0, 0.68, 0.5, 1.0],  # R. Mehta <-> Rahul Mehta + context
        [0.58, 0.50, 1.0, 0.45, 0.0, 1.0],  # A. Kapoor <-> Ananya Kapoor
        [0.72, 0.67, 1.0, 0.62, 0.5, 1.0],  # r.mehta@ <-> Rahul Mehta
        [0.86, 0.80, 0.0, 0.60, 0.5, 1.0],  # Typo/spelling variant + context
        [0.60, 0.50, 0.0, 0.78, 1.0, 1.0],  # Email handle overlap + co-occurring record
        [0.92, 1.00, 0.0, 0.55, 0.0, 1.0],  # Identical email local-part across domains
        [0.25, 0.00, 0.0, 0.80, 1.0, 0.0],  # Same record account+person contextual link
        [0.18, 0.00, 0.0, 0.15, 0.0, 1.0],  # Unrelated entities
        [0.42, 0.00, 0.0, 0.20, 0.0, 1.0],  # Weak character overlap only
        [0.52, 0.33, 0.0, 0.12, 0.0, 1.0],  # Shared surname or short token, unrelated context
        [0.35, 0.00, 0.0, 0.30, 0.0, 0.0],  # Single-source unrelated pair
    ]
    y_train = [1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0]

    # Synthetic calibration benchmark profiles:
    # [file_cov, ver_ratio, open_gap_ratio, high_gap_density, pend_ent_ratio, pend_inc_ratio, ts_comp, cross_corr]
    X_cal = [
        # READY_FOR_REVIEW (score ~84..98)
        [1.0, 1.00, 0.00, 0.00, 0.00, 0.00, 1.00, 1.00],
        [1.0, 0.90, 0.00, 0.00, 0.00, 0.00, 0.95, 0.90],
        [1.0, 0.85, 0.05, 0.00, 0.00, 0.00, 0.90, 0.85],
        [0.9, 0.80, 0.05, 0.00, 0.00, 0.00, 0.88, 0.80],
        [1.0, 0.78, 0.00, 0.00, 0.00, 0.00, 0.85, 0.75],
        [0.8, 0.95, 0.00, 0.00, 0.00, 0.00, 1.00, 0.85],
        # REVIEW_RECOMMENDED (score ~58..80)
        [1.0, 0.50, 0.25, 0.00, 0.30, 0.30, 0.85, 0.65],
        [0.8, 0.60, 0.20, 0.00, 0.20, 0.20, 0.80, 0.60],
        [1.0, 0.40, 0.30, 0.15, 0.40, 0.25, 0.75, 0.55],
        [0.7, 0.55, 0.15, 0.00, 0.50, 0.30, 0.80, 0.50],
        [1.0, 0.35, 0.35, 0.15, 0.25, 0.40, 0.70, 0.60],
        [0.6, 0.45, 0.25, 0.10, 0.30, 0.25, 0.78, 0.50],
        [1.0, 0.68, 0.15, 0.00, 0.10, 0.15, 0.82, 0.70],
        # SIGNIFICANT_EVIDENCE_GAPS (score ~12..52)
        [0.2, 0.10, 0.80, 0.60, 0.80, 0.80, 0.30, 0.15],
        [0.3, 0.00, 0.75, 0.50, 0.70, 0.70, 0.40, 0.20],
        [0.5, 0.15, 0.70, 0.45, 0.60, 0.60, 0.45, 0.25],
        [0.8, 0.20, 0.65, 0.40, 0.50, 0.50, 0.50, 0.30],
        [0.0, 0.00, 1.00, 0.00, 0.00, 0.00, 0.00, 0.00],
        [0.4, 0.25, 0.60, 0.45, 0.65, 0.55, 0.42, 0.25],
        [0.6, 0.10, 0.85, 0.55, 0.75, 0.70, 0.35, 0.20],
    ]
    y_scores = [
        97.0, 93.0, 89.0, 86.0, 84.0, 88.0,
        73.0, 76.0, 65.0, 70.0, 62.0, 68.0, 79.0,
        24.0, 28.0, 36.0, 44.0, 12.0, 41.0, 26.0,
    ]
    y_labels = [
        "READY_FOR_REVIEW", "READY_FOR_REVIEW", "READY_FOR_REVIEW", "READY_FOR_REVIEW", "READY_FOR_REVIEW", "READY_FOR_REVIEW",
        "REVIEW_RECOMMENDED", "REVIEW_RECOMMENDED", "REVIEW_RECOMMENDED", "REVIEW_RECOMMENDED", "REVIEW_RECOMMENDED", "REVIEW_RECOMMENDED", "REVIEW_RECOMMENDED",
        "SIGNIFICANT_EVIDENCE_GAPS", "SIGNIFICANT_EVIDENCE_GAPS", "SIGNIFICANT_EVIDENCE_GAPS", "SIGNIFICANT_EVIDENCE_GAPS", "SIGNIFICANT_EVIDENCE_GAPS", "SIGNIFICANT_EVIDENCE_GAPS", "SIGNIFICANT_EVIDENCE_GAPS",
    ]


    scaler = StandardScaler()
    x = scaler.fit_transform(X_cal)
    reg = Ridge(alpha=1.2).fit(x, y_scores)
    data = dict(version="legacy-v1", sklearn=sklearn.__version__,
                er=linear(ai._make_logreg().fit(X_train, y_train)),
                readiness=dict(names=ai._READINESS_FEATURES, mean=scaler.mean_.tolist(),
                               scale=scaler.scale_.tolist(), weights=reg.coef_.tolist(),
                               bias=float(reg.intercept_), classifier=linear(ai._make_logreg().fit(x, y_labels))))
    for name, examples in vars(ai).items():
        if name.endswith("_EXEMPLARS"):
            pairs = [(text, label) for label, texts in examples.items() for text in texts]
            texts, labels = zip(*pairs)
            vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
            clf = ai._make_logreg(4).fit(vec.fit_transform(texts), labels)
            data[name] = dict(vocabulary=vec.vocabulary_, idf=vec.idf_.tolist(), classifier=linear(clf))
    path = Path(ai.__file__).with_name("baseline-v1.json")
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), default=int).encode()
    path.write_bytes(raw)
    path.with_suffix(".sha256").write_bytes(hashlib.sha256(raw).hexdigest().encode())


if __name__ == "__main__":
    build()
