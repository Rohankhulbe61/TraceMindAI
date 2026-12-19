"""Shared Machine Learning & NLP Intelligence Module for TraceMind AI.

Provides reusable, cached ML models with graceful pure-Python fallbacks so all
investigative engines work cleanly in both full-ML and lean serverless runtimes:
1. Hybrid Zero-Shot Neural Embedding + Calibrated LogisticRegression text classifiers
2. spaCy linguistic analysis (dependency negation, action verbs, MONEY/DATE/TIME NER, artifact noun chunks)
3. Trained pairwise ML Entity Resolution scorer (char n-gram + contextual embeddings + LogisticRegression)
4. Semantic Agglomerative Clustering for deduplication & timeline topic grouping
5. Statistical Temporal Outlier detection (IsolationForest + robust MAD z-score)
6. LexRank (NetworkX PageRank over embedding similarity) + MMR salience summarization
7. Calibrated ML Readiness Assessment regressor & classifier with feature attribution
"""

from difflib import SequenceMatcher
import inspect
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

import networkx as nx

from app.services.embedding_service import (
    compute_cross_cosine_matrix,
    encode_texts_batch,
    get_domain_prediction_cache,
    get_embedding_model,
    pairwise_cosine_matrix,
)
from app.services.entity_service import get_spacy_nlp


# ---------------------------------------------------------------------------
# 1. Curated Domain Training Exemplars
# ---------------------------------------------------------------------------

CHRONOTRACE_EXEMPLARS: Dict[str, List[str]] = {
    "AUTHENTICATION": [
        "User logged into corporate portal via SSO token from remote IP",
        "MFA challenge verified and OTP session authenticated",
        "Password reset request initiated for user account",
        "Failed sign-in attempt detected on identity provider",
        "VPN authentication session started from external endpoint",
        "Credential check succeeded for finance analyst mailbox login",
    ],
    "TRANSACTION": [
        "Wire transfer initiated to beneficiary bank account",
        "Payment disbursement executed and ledger entry posted",
        "NEFT RTGS IMPS or UPI funds transfer settled via UTR",
        "Bank ledger shows outgoing payment amount debited from account",
        "Invoice settlement payment submitted for vendor payout",
        "Financial transaction pending clearing confirmation",
    ],
    "COMMUNICATION": [
        "Email message sent requesting urgent vendor settlement",
        "Internal chat transcript confirming payment instruction",
        "Correspondent replied on chat channel regarding transfer request",
        "Email correspondence forwarded approval memo to finance desk",
        "Messaging conversation discussing account transfer details",
        "Sender disputed or acknowledged authorization over email",
    ],
    "SYSTEM_LOG": [
        "HTTP POST request logged on payment API gateway endpoint",
        "Server audit log recorded session activity and client IP",
        "Application server telemetry recorded firewall or database access",
        "Endpoint request trace captured user agent and remote host",
        "Web server access log entry with status code and path",
        "System audit daemon recorded configuration or session event",
    ],
    "INCIDENT_REPORT": [
        "Preliminary incident report summarizing reported unauthorized activity",
        "Forensic assessment memorandum documenting initial case observations",
        "Investigation narrative outlining cross-channel evidence summary",
        "Compliance incident briefing prepared for analyst review",
        "Executive summary of suspicious financial disbursement inquiry",
    ],
}

WORKFLOW_STAGE_EXEMPLARS: Dict[str, List[str]] = {
    "AUTHENTICATION": [
        "User authenticated with password OTP MFA or SSO login",
        "Remote VPN or portal login session established from IP address",
        "Account credential verification or password reset occurred",
    ],
    "INITIATION": [
        "Payment transfer request submitted or wire instruction sent",
        "User asked finance team via email or chat to initiate settlement",
        "Approval request or invoice settlement instruction originated",
    ],
    "EXECUTION": [
        "Disbursement executed and bank ledger posted debit transfer",
        "Transaction processed and funds remitted to beneficiary account",
        "Payment gateway executed transfer request on core ledger",
    ],
    "CONFIRMATION": [
        "Settlement confirmed and bank UTR receipt acknowledged",
        "Beneficiary funds credited and reconciliation receipt logged",
        "Bank statement confirmed completed clearing of transfer",
    ],
}

AUTHORIZATION_STANCE_EXEMPLARS: Dict[str, List[str]] = {
    "AFFIRMATIVE": [
        "Transaction was explicitly authorized and approved by account holder",
        "Finance analyst confirmed and verified legitimate vendor settlement",
        "User acknowledged initiating and approving the payment transfer",
        "Approved request executed with valid managerial sign-off",
        "Confirmed authorized disbursement to designated beneficiary",
    ],
    "DENIAL_DISPUTE": [
        "Unauthorized transaction that account holder never requested",
        "User denied initiating or approving the payment disbursement",
        "Suspicious transfer occurred without authorization or consent",
        "Account compromised and transfer disputed as unrecognized activity",
        "Never authorized this wire payment or password reset",
    ],
    "NEUTRAL": [
        "System log recorded routine API request timestamp and IP address",
        "Ledger entry shows transaction reference and account balance",
        "Preliminary report lists date and contact information for review",
        "Pending verification of supporting documentation and logs",
    ],
}

NL_INTENT_EXEMPLARS: Dict[str, List[str]] = {
    "EVIDENCE_GAPS": [
        "Show missing evidence or unconfirmed transactions",
        "Which records lack supporting proof or confirmation",
        "Find missing timestamps or uncorroborated claims",
        "Where are the evidence gaps or missing documents",
        "Transactions without settlement receipt or bank confirmation",
    ],
    "CONSISTENCY_FINDINGS": [
        "Show conflicting claims or contradictions across files",
        "Where do transaction amounts disagree or mismatch",
        "Find timestamp discrepancies or metadata conflicts",
        "Are there inconsistencies between email and bank ledger",
        "Show disputed or unauthorized vs authorized conflicts",
    ],
    "ENTITY_RESOLUTION": [
        "Who might be the same person or alias across sources",
        "Show unresolved entity links and candidate identity matches",
        "Match names email handles and abbreviations like initials",
        "Which accounts and people might be linked entities",
    ],
    "COMMUNICATIONS": [
        "Show emails and chat messages sent between participants",
        "Find internal chat conversations or email correspondence",
        "What messages were exchanged about the transfer",
    ],
    "TRANSACTIONS": [
        "Show money transfers payments and bank disbursements",
        "Find UTR or transaction ledger records and wire amounts",
        "Which accounts sent or received funds",
    ],
    "TIMELINE_EVENTS": [
        "Show chronological sequence of events over time",
        "What happened after 10:00 or before the login",
        "Reconstruct timeline order of logins and transfers",
    ],
}

_DOMAIN_CLASSIFIER_CACHE: Dict[str, Dict[str, Any]] = {}
_ER_CLASSIFIER_CACHE: Optional[Tuple[Any, str]] = None
_READINESS_MODEL_CACHE: Optional[Tuple[Any, Any, Any, List[str]]] = None


# ---------------------------------------------------------------------------
# 2. Hybrid Zero-Shot Neural + Calibrated LogisticRegression Classifier
# ---------------------------------------------------------------------------

def _softmax(scores: Sequence[float], temperature: float = 1.0) -> List[float]:
    if not scores:
        return []
    t = max(temperature, 1e-4)
    scaled = [s / t for s in scores]
    m = max(scaled)
    exps = [math.exp(x - m) for x in scaled]
    denom = sum(exps) or 1.0
    return [e / denom for e in exps]


def _normalize_vector(vec: List[float]) -> List[float]:
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _make_logreg(c_val: float = 3.0, max_iter: int = 600):
    from sklearn.linear_model import LogisticRegression

    params = inspect.signature(LogisticRegression).parameters
    if "alpha" in params:
        return LogisticRegression(alpha=1.0 / max(c_val, 1e-4), max_iter=max_iter, random_state=42)
    return LogisticRegression(C=c_val, max_iter=max_iter, random_state=42)


def _get_domain_classifier(domain: str, exemplars: Dict[str, List[str]]) -> Dict[str, Any]:
    emb_model, emb_status = get_embedding_model()
    cache_key = f"{domain}::{emb_status}"
    if cache_key in _DOMAIN_CLASSIFIER_CACHE:
        return _DOMAIN_CLASSIFIER_CACHE[cache_key]

    labels = list(exemplars.keys())
    train_texts: List[str] = []
    train_labels: List[str] = []
    for lbl in labels:
        for ex in exemplars[lbl]:
            train_texts.append(ex)
            train_labels.append(lbl)

    # 1. Calibrated sklearn TF-IDF + LogisticRegression
    sk_vec = None
    sk_clf = None
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer

        sk_vec = TfidfVectorizer(ngram_range=(1, 2), stop_words="english", sublinear_tf=True)
        X_train = sk_vec.fit_transform(train_texts)
        sk_clf = _make_logreg(c_val=4.0, max_iter=600)
        sk_clf.fit(X_train, train_labels)
    except Exception:
        sk_vec = None
        sk_clf = None

    # 2. Neural embedding centroids (when SentenceTransformer is active)
    centroids: Optional[Dict[str, Any]] = None
    if emb_model is not None:
        try:
            import numpy as np

            centroids = {}
            for lbl in labels:
                vecs, _ = encode_texts_batch(exemplars[lbl])
                mean_vec = np.mean(vecs, axis=0)
                norm = float(np.linalg.norm(mean_vec)) or 1.0
                centroids[lbl] = (mean_vec / norm).astype(np.float32)
        except Exception:
            centroids = None

    bundle = {
        "labels": labels,
        "centroids": centroids,
        "sk_vec": sk_vec,
        "sk_clf": sk_clf,
        "exemplars": exemplars,
        "has_neural": centroids is not None,
        "has_sklearn": sk_clf is not None,
    }
    _DOMAIN_CLASSIFIER_CACHE[cache_key] = bundle
    return bundle


def classify_domain_texts(
    domain: str,
    exemplars: Dict[str, List[str]],
    texts: List[str],
) -> List[Tuple[str, float, Dict[str, float], str]]:
    """Classify a batch of texts into domain labels using neural prototypes + LogisticRegression."""
    if not texts:
        return []

    _, emb_status = get_embedding_model()
    pred_cache = get_domain_prediction_cache()
    domain_sig = (domain, tuple(exemplars.keys()), emb_status)
    if pred_cache is not None:
        unique_missing = list(dict.fromkeys(t for t in texts if (domain_sig, t) not in pred_cache))
        if not unique_missing:
            return [pred_cache[(domain_sig, t)] for t in texts]
        batch_inputs = unique_missing
    else:
        batch_inputs = texts

    bundle = _get_domain_classifier(domain, exemplars)
    labels: List[str] = bundle["labels"]
    centroids = bundle["centroids"]
    sk_vec = bundle["sk_vec"]
    sk_clf = bundle["sk_clf"]

    # Neural prototype probabilities
    neural_probs_list: Optional[List[List[float]]] = None
    if centroids is not None:
        try:
            import numpy as np

            text_vecs, _ = encode_texts_batch(batch_inputs)
            centroid_mat = np.stack([centroids[lbl] for lbl in labels], axis=0)
            sims_mat = text_vecs @ centroid_mat.T
            neural_probs_list = [_softmax([float(v) for v in row], temperature=0.09) for row in sims_mat]
        except Exception:
            neural_probs_list = None

    # Sklearn LogisticRegression probabilities
    sk_probs_list: Optional[List[List[float]]] = None
    if sk_vec is not None and sk_clf is not None:
        try:
            X_q = sk_vec.transform(batch_inputs)
            raw_probs = sk_clf.predict_proba(X_q)
            class_to_idx = {c: idx for idx, c in enumerate(sk_clf.classes_)}
            sk_probs_list = []
            for row in raw_probs:
                sk_probs_list.append([float(row[class_to_idx[lbl]]) for lbl in labels])
        except Exception:
            sk_probs_list = None

    # Pure-Python TF-IDF centroid fallback if both neural & sklearn are unavailable
    fallback_probs_list: Optional[List[List[float]]] = None
    if neural_probs_list is None and sk_probs_list is None:
        label_texts = [" ".join(exemplars[lbl]) for lbl in labels]
        cross_sims, _ = compute_cross_cosine_matrix(batch_inputs, label_texts)
        fallback_probs_list = [_softmax(row, temperature=0.12) for row in cross_sims]

    if neural_probs_list is not None and sk_probs_list is not None:
        backend_label = "sentence-transformers+logreg"
    elif neural_probs_list is not None:
        backend_label = "sentence-transformers-prototype"
    elif sk_probs_list is not None:
        backend_label = "sklearn-tfidf-logreg"
    else:
        backend_label = "pure-python-tfidf-prototype"

    computed: List[Tuple[str, float, Dict[str, float], str]] = []
    for idx in range(len(batch_inputs)):
        if neural_probs_list is not None and sk_probs_list is not None:
            blended = [
                0.68 * neural_probs_list[idx][k] + 0.32 * sk_probs_list[idx][k]
                for k in range(len(labels))
            ]
        elif neural_probs_list is not None:
            blended = neural_probs_list[idx]
        elif sk_probs_list is not None:
            blended = sk_probs_list[idx]
        else:
            blended = fallback_probs_list[idx]  # type: ignore[index]

        prob_map = {lbl: round(float(p), 4) for lbl, p in zip(labels, blended)}
        best_idx = max(range(len(labels)), key=lambda k: blended[k])
        computed.append((labels[best_idx], round(float(blended[best_idx]), 4), prob_map, backend_label))

    if pred_cache is not None:
        for t, res in zip(batch_inputs, computed, strict=True):
            pred_cache[(domain_sig, t)] = res
        return [pred_cache[(domain_sig, t)] for t in texts]
    return computed


def classify_domain_text(
    domain: str,
    exemplars: Dict[str, List[str]],
    text: str,
) -> Tuple[str, float, Dict[str, float], str]:
    res = classify_domain_texts(domain, exemplars, [text or ""])
    return res[0]


# ---------------------------------------------------------------------------
# 3. spaCy Linguistic & Semantic Signal Extraction
# ---------------------------------------------------------------------------

_SCALE_FACTORS = {
    "k": 1_000.0,
    "thousand": 1_000.0,
    "lakh": 100_000.0,
    "lakhs": 100_000.0,
    "lac": 100_000.0,
    "lacs": 100_000.0,
    "million": 1_000_000.0,
    "mn": 1_000_000.0,
    "m": 1_000_000.0,
    "crore": 10_000_000.0,
    "crores": 10_000_000.0,
}

_WORD_NUMBERS = {
    "hundred": 100,
    "thousand": 1_000,
    "lakh": 100_000,
    "million": 1_000_000,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "twenty-five": 25,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}

_AUTH_VERB_LEMMAS = {"authorize", "authorise", "approve", "request", "initiate", "confirm", "verify", "sanction", "consent", "recognize"}
_DENIAL_LEMMAS = {"deny", "dispute", "reject", "revoke", "compromise", "unauthorized", "unauthorised", "unrecognized"}
_REF_VERB_LEMMAS = {"see", "attach", "enclose", "check", "verify", "refer", "provide", "review", "missing", "await"}
_ARTIFACT_NOUNS = {
    "invoice", "receipt", "memo", "memorandum", "statement", "log", "logs", "ledger",
    "approval", "ticket", "slip", "audit", "report", "record", "export", "transcript",
    "document", "file", "kyc", "otp", "confirmation", "voucher",
}


def _parse_spoken_or_scaled_amount(raw: str) -> Optional[float]:
    txt = (raw or "").strip().lower()
    if not txt:
        return None
    # Reject likely IDs/dates/IPs
    if re.search(r"\b(?:txn|utr|acc|acct|inv|ref)[-_]", txt) or re.search(r"\d+\.\d+\.\d+", txt):
        return None

    m = re.search(r"([\d,]+(?:\.\d+)?)\s*(k|thousand|lakhs?|lacs?|million|mn|crores?|m\b)?", txt)
    if m:
        num_s = m.group(1).replace(",", "")
        try:
            base = float(num_s)
            scale = _SCALE_FACTORS.get((m.group(2) or "").strip(), 1.0)
            val = base * scale
            if val > 0:
                return val
        except ValueError:
            pass

    # Written-word number fallback (e.g., "twenty-five thousand rupees")
    tokens = re.findall(r"[a-z]+(?:-[a-z]+)?", txt)
    total = 0.0
    current = 0.0
    matched_word = False
    for tok in tokens:
        if tok in _WORD_NUMBERS:
            matched_word = True
            v = float(_WORD_NUMBERS[tok])
            if v >= 100:
                current = (current or 1.0) * v
                if v >= 1000:
                    total += current
                    current = 0.0
            else:
                current += v
    val = total + current
    return val if matched_word and val > 0 else None


def extract_nlp_signals(text: str, *, doc=None) -> Dict[str, Any]:
    """Run spaCy dependency/POS/NER analysis with graceful regex fallback."""
    snippet = (text or "")[:3000]
    low = snippet.lower()
    nlp, nlp_status = get_spacy_nlp()

    has_action_verb = False
    is_negated_auth = False
    is_affirmed_auth = False
    negation_cues: List[str] = []
    monetary_amounts: List[Tuple[str, float]] = []
    temporal_mentions: List[str] = []
    referenced_artifacts: List[str] = []

    if nlp is not None and (nlp.has_pipe("parser") or nlp.has_pipe("ner")):
        if doc is None:
            doc = nlp(snippet)
        for tok in doc:
            lemma = tok.lemma_.lower()
            if tok.pos_ == "VERB" and lemma not in {"be", "have", "do"}:
                has_action_verb = True

            # Dependency-aware negation on authorization predicates
            if tok.dep_ == "neg" or lemma in {"never", "without"}:
                head = tok.head
                head_lemma = head.lemma_.lower()
                if head_lemma in _AUTH_VERB_LEMMAS or any(c.lemma_.lower() in _AUTH_VERB_LEMMAS for c in head.children):
                    # Avoid double-negation false positives like "not unauthorized"
                    if "unauthoriz" not in head.text.lower():
                        is_negated_auth = True
                        negation_cues.append(f"{tok.text} {head.text}".strip())

            if lemma in _DENIAL_LEMMAS or tok.text.lower() in {"unauthorized", "unauthorised", "unrecognized"}:
                has_neg_mod = any(
                    c.dep_ == "neg" or c.lemma_.lower() in {"not", "never", "no"}
                    for c in tok.children
                ) or (
                    tok.dep_ in {"acomp", "attr", "oprd"}
                    and any(c.dep_ == "neg" or c.lemma_.lower() in {"not", "never"} for c in tok.head.children)
                )
                if not has_neg_mod:
                    is_negated_auth = True
                    negation_cues.append(tok.text)
                else:
                    is_affirmed_auth = True
            elif lemma in _AUTH_VERB_LEMMAS:
                has_neg_child = any(c.dep_ == "neg" or c.lemma_.lower() in {"never", "no", "without"} for c in tok.children)
                if not has_neg_child:
                    is_affirmed_auth = True

        # NER entities for MONEY, CARDINAL+currency, DATE, TIME
        for ent in doc.ents:
            if ent.label_ == "MONEY":
                val = _parse_spoken_or_scaled_amount(ent.text)
                if val is not None:
                    monetary_amounts.append((ent.text.strip(), val))
            elif ent.label_ == "CARDINAL" and ent.end < len(doc):
                next_tok = doc[ent.end].text.lower().strip(".,;:")
                if next_tok in {"rupees", "rupee", "inr", "rs", "dollars", "dollar", "usd", "euros", "euro"}:
                    phrase = f"{ent.text} {doc[ent.end].text}".strip()
                    val = _parse_spoken_or_scaled_amount(ent.text)
                    if val is not None:
                        monetary_amounts.append((phrase, val))
            elif ent.label_ in {"DATE", "TIME"}:
                temporal_mentions.append(ent.text.strip())

        # Noun chunks for referenced artifacts (requires parser)
        if nlp.has_pipe("parser"):
            for chunk in doc.noun_chunks:
                c_low = chunk.text.lower().strip()
                c_words = set(re.findall(r"[a-z]+", c_low))
                if not (c_words & _ARTIFACT_NOUNS):
                    continue
                root_head_lemma = chunk.root.head.lemma_.lower()
                window_before = doc[max(0, chunk.start - 3) : chunk.start].text.lower()
                if (
                    root_head_lemma in _REF_VERB_LEMMAS
                    or any(w in window_before for w in ("attached", "see", "missing", "enclosed", "check", "verify", "pending", "without"))
                ):
                    cleaned = chunk.text.strip(" .,;:\"'()[]")
                    if 4 <= len(cleaned) <= 64:
                        referenced_artifacts.append(cleaned)
    else:
        # Lightweight syntactic fallback when spaCy parser/NER isn't loaded
        if re.search(r"\b(?:logged|initiated|approved|executed|sent|received|created|updated|requested|denied|reset|accessed|transferred|paid)\b", low):
            has_action_verb = True
        if re.search(r"\b(?:never|not|did\s+not|without)\s+(?:\w+\s+)?(?:authori[sz]e[d]?|approve[d]?|request(?:ed)?|initiate[d]?|confirm(?:ed)?)\b", low):
            is_negated_auth = True
            negation_cues.append("negated_auth_phrase")
        elif re.search(r"\b(?:unauthori[sz]ed|disputed|unrecognized|compromised|denied)\b", low):
            is_negated_auth = True
            negation_cues.append("denial_term")
        elif re.search(r"\b(?:authori[sz]ed|approved|confirmed|verified)\b", low):
            is_affirmed_auth = True

    # Catch scaled currency expressions like "INR 25k" or "2.5 lakh" even if spaCy missed them
    for m in re.finditer(r"(?:₹|INR|Rs\.?|USD|\$)\s*([\d,]+(?:\.\d+)?\s*(?:k|thousand|lakhs?|lacs?|million|mn|crores?)?)", snippet, re.IGNORECASE):
        val = _parse_spoken_or_scaled_amount(m.group(1))
        if val is not None:
            monetary_amounts.append((m.group(0).strip(), val))

    return {
        "nlp_status": nlp_status,
        "has_action_verb": has_action_verb,
        "is_negated_auth": is_negated_auth,
        "is_affirmed_auth": is_affirmed_auth and not is_negated_auth,
        "negation_cues": list(dict.fromkeys(negation_cues)),
        "monetary_amounts": monetary_amounts,
        "temporal_mentions": list(dict.fromkeys(temporal_mentions)),
        "referenced_artifacts": list(dict.fromkeys(referenced_artifacts)),
    }


# ---------------------------------------------------------------------------
# 4. Trained Pairwise Entity Resolution ML Classifier
# ---------------------------------------------------------------------------

_ER_WEIGHTS_CACHE: Optional[Tuple[Tuple[float, ...], float, str]] = None


def _get_er_classifier() -> Tuple[Any, str]:
    global _ER_CLASSIFIER_CACHE, _ER_WEIGHTS_CACHE
    if _ER_CLASSIFIER_CACHE is not None:
        return _ER_CLASSIFIER_CACHE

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

    try:
        clf = _make_logreg(c_val=3.0, max_iter=500)
        clf.fit(X_train, y_train)
        # Ensure class 1 is index 1 so sigmoid(w . x + b) yields P(y=1)
        sign = 1.0 if int(clf.classes_[1]) == 1 else -1.0
        weights = tuple(float(w) * sign for w in clf.coef_[0])
        bias = float(clf.intercept_[0]) * sign
        _ER_WEIGHTS_CACHE = (weights, bias, "sklearn-logreg+char-ngram+context-emb")
        _ER_CLASSIFIER_CACHE = (clf, "sklearn-logreg+char-ngram+context-emb")
    except Exception:
        _ER_WEIGHTS_CACHE = None
        _ER_CLASSIFIER_CACHE = (None, "logistic-heuristic+context-emb")
    return _ER_CLASSIFIER_CACHE


def compute_char_ngram_similarities(pairs: List[Tuple[str, str]]) -> List[float]:
    """Compute TF-IDF char_wb (2-4) cosine similarity for string pairs with SequenceMatcher fallback."""
    if not pairs:
        return []
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.metrics.pairwise import paired_cosine_distances

        all_strs = [a for a, _ in pairs] + [b for _, b in pairs]
        vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4))
        mat = vec.fit_transform(all_strs)
        n = len(pairs)
        dists = paired_cosine_distances(mat[:n], mat[n:])
        return [max(0.0, min(1.0, float(1.0 - d))) for d in dists]
    except Exception:
        return [SequenceMatcher(None, a.lower(), b.lower()).ratio() for a, b in pairs]


def score_entity_pair_ml(
    *,
    char_ngram_sim: float,
    token_jaccard: float,
    initial_match: float,
    context_sem_sim: float,
    shared_records_count: int,
    cross_source: bool,
) -> Tuple[float, str]:
    """Score candidate entity resolution link using trained LogisticRegression or logistic fallback."""
    shared_norm = min(1.0, shared_records_count / 2.0)
    cross_f = 1.0 if cross_source else 0.0

    _get_er_classifier()
    if _ER_WEIGHTS_CACHE is not None:
        weights, bias, method_label = _ER_WEIGHTS_CACHE
        z = (
            bias
            + weights[0] * char_ngram_sim
            + weights[1] * token_jaccard
            + weights[2] * initial_match
            + weights[3] * context_sem_sim
            + weights[4] * shared_norm
            + weights[5] * cross_f
        )
        prob = 1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, z))))
    else:
        method_label = "logistic-heuristic+context-emb"
        z = -2.4 + 2.2 * char_ngram_sim + 1.4 * token_jaccard + 1.5 * initial_match + 1.6 * context_sem_sim + 1.1 * shared_norm + 0.5 * cross_f
        prob = 1.0 / (1.0 + math.exp(-z))
    return round(max(0.0, min(0.99, prob)), 4), method_label


# ---------------------------------------------------------------------------
# 5. Statistical Temporal Anomaly Detector & Semantic Clustering
# ---------------------------------------------------------------------------

def detect_temporal_outliers(deltas_minutes: List[float]) -> Tuple[List[bool], str]:
    """Identify anomalous cross-source time intervals via IsolationForest + robust MAD z-score."""
    if not deltas_minutes:
        return [], "none"

    n = len(deltas_minutes)
    med = sorted(deltas_minutes)[n // 2]
    abs_devs = sorted(abs(x - med) for x in deltas_minutes)
    mad = abs_devs[n // 2] or 1.0
    mad_flags = [abs(x - med) / (1.4826 * mad) >= 3.0 and x >= 30.0 for x in deltas_minutes]

    if n >= 6:
        try:
            import numpy as np
            from sklearn.ensemble import IsolationForest

            arr = np.array(deltas_minutes, dtype=np.float32).reshape(-1, 1)
            iso = IsolationForest(contamination=0.15, random_state=42)
            preds = iso.fit_predict(arr)
            flags = [(p == -1 and d >= 25.0) or m for p, d, m in zip(preds, deltas_minutes, mad_flags)]
            return flags, "IsolationForest+MAD"
        except Exception:
            pass

    return mad_flags, "robust-MAD-zscore"


def cluster_texts_semantically(
    texts: List[str],
    similarity_threshold: float = 0.76,
    *,
    precomputed_vecs=None,
    precomputed_backend: Optional[str] = None,
) -> Tuple[List[List[int]], str]:
    """Group semantically equivalent/duplicate texts using AgglomerativeClustering over embeddings."""
    if not texts:
        return [], "none"
    if len(texts) == 1:
        return [[0]], "single"

    if precomputed_vecs is not None:
        vecs = precomputed_vecs
        backend = precomputed_backend or "cached"
    else:
        vecs, backend = encode_texts_batch(texts)
    n = len(texts)

    try:
        import numpy as np
        from sklearn.cluster import AgglomerativeClustering

        if isinstance(vecs, list):
            sim_mat = pairwise_cosine_matrix(vecs)
            dist_mat = np.clip(1.0 - np.array(sim_mat, dtype=np.float32), 0.0, 2.0)
            clustering = AgglomerativeClustering(
                n_clusters=None,
                metric="precomputed",
                linkage="average",
                distance_threshold=max(0.05, 1.0 - similarity_threshold),
            )
            labels = clustering.fit_predict(dist_mat)
        else:
            clustering = AgglomerativeClustering(
                n_clusters=None,
                metric="cosine",
                linkage="average",
                distance_threshold=max(0.05, 1.0 - similarity_threshold),
            )
            labels = clustering.fit_predict(vecs)

        groups: Dict[int, List[int]] = {}
        for idx, lbl in enumerate(labels):
            groups.setdefault(int(lbl), []).append(idx)
        return list(groups.values()), f"AgglomerativeClustering({backend})"
    except Exception:
        sim_mat = pairwise_cosine_matrix(vecs)
        visited = set()
        clusters: List[List[int]] = []
        for i in range(n):
            if i in visited:
                continue
            comp = [i]
            visited.add(i)
            for j in range(i + 1, n):
                if j not in visited and sim_mat[i][j] >= similarity_threshold:
                    comp.append(j)
                    visited.add(j)
            clusters.append(comp)
        return clusters, f"cosine-connected-components({backend})"


# ---------------------------------------------------------------------------
# 6. LexRank + MMR Salience Summarization for Narrative Synthesis
# ---------------------------------------------------------------------------

def rank_salient_records_lexrank_mmr(
    texts: List[str],
    top_k: int = 6,
    lambda_div: float = 0.72,
) -> Tuple[List[int], str]:
    """Select central, non-redundant indices using LexRank (PageRank) + Maximal Marginal Relevance."""
    n = len(texts)
    if n <= 1:
        return list(range(n)), "all-items"
    target_k = min(top_k, n)

    vecs, backend = encode_texts_batch(texts)
    sim_mat = pairwise_cosine_matrix(vecs)

    # LexRank centrality via NetworkX PageRank
    G = nx.Graph()
    for i in range(n):
        G.add_node(i)
    for i in range(n):
        for j in range(i + 1, n):
            w = max(0.0, float(sim_mat[i][j]))
            if w >= 0.12:
                G.add_edge(i, j, weight=w)

    if G.number_of_edges() > 0:
        try:
            centrality = nx.pagerank(G, weight="weight")
        except Exception:
            try:
                from networkx.algorithms.link_analysis.pagerank_alg import _pagerank_python

                centrality = _pagerank_python(G, weight="weight")
            except Exception:
                # Pure-Python weighted degree centrality fallback if PageRank solvers fail
                w_sums = {
                    node: sum(float(data.get("weight", 1.0)) for _, _, data in G.edges(node, data=True))
                    for node in G.nodes()
                }
                total_w = sum(w_sums.values()) or 1.0
                centrality = {node: val / total_w for node, val in w_sums.items()}
    else:
        centrality = {i: 1.0 / n for i in range(n)}

    selected: List[int] = []
    remaining = list(range(n))
    while remaining and len(selected) < target_k:
        best_idx = remaining[0]
        best_mmr = -float("inf")
        for cand in remaining:
            red = max((float(sim_mat[cand][s]) for s in selected), default=0.0)
            mmr = lambda_div * float(centrality.get(cand, 0.0)) - (1.0 - lambda_div) * red
            if mmr > best_mmr:
                best_mmr = mmr
                best_idx = cand
        selected.append(best_idx)
        remaining.remove(best_idx)

    return selected, f"LexRank+MMR({backend})"


# ---------------------------------------------------------------------------
# 7. Calibrated ML Readiness Assessment Regressor & Classifier
# ---------------------------------------------------------------------------

_READINESS_FEATURES = [
    "file_coverage",
    "verified_ratio",
    "open_gap_ratio",
    "high_gap_density",
    "pending_entity_ratio",
    "pending_inconsistency_ratio",
    "ts_completeness",
    "cross_file_corroboration",
]


def _get_readiness_models() -> Tuple[Any, Any, Any, List[str]]:
    global _READINESS_MODEL_CACHE
    if _READINESS_MODEL_CACHE is not None:
        return _READINESS_MODEL_CACHE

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

    try:
        from sklearn.linear_model import Ridge
        from sklearn.preprocessing import StandardScaler

        scaler = StandardScaler()
        X_scaled = scaler.fit_transform(X_cal)
        reg = Ridge(alpha=1.2, random_state=42)
        reg.fit(X_scaled, y_scores)
        clf = _make_logreg(c_val=3.0, max_iter=500)
        clf.fit(X_scaled, y_labels)
        _READINESS_MODEL_CACHE = (scaler, reg, clf, _READINESS_FEATURES)
    except Exception:
        _READINESS_MODEL_CACHE = (None, None, None, _READINESS_FEATURES)
    return _READINESS_MODEL_CACHE


def predict_readiness_ml(feature_map: Dict[str, float]) -> Dict[str, Any]:
    """Predict readiness score, category probabilities, and per-feature attributions via trained ML models."""
    vec = [float(feature_map.get(name, 0.0)) for name in _READINESS_FEATURES]
    scaler, reg, clf, names = _get_readiness_models()

    if scaler is not None and reg is not None and clf is not None:
        X_scaled = scaler.transform([vec])
        pred_score = max(0.0, min(100.0, round(float(reg.predict(X_scaled)[0]), 1)))
        probs_raw = clf.predict_proba(X_scaled)[0]
        class_probs = {str(c): round(float(p), 3) for c, p in zip(clf.classes_, probs_raw)}
        pred_level = max(class_probs, key=lambda k: class_probs[k])

        # Exact linear feature contribution relative to training mean
        contributions = {
            name: round(float(reg.coef_[i] * X_scaled[0][i]), 2)
            for i, name in enumerate(names)
        }
        model_backend = "sklearn-Ridge+LogisticRegression"
    else:
        raw = (
            18.0 * vec[0]
            + 20.0 * vec[1]
            + 12.0 * vec[6]
            + 10.0 * vec[7]
            - 26.0 * vec[2]
            - 22.0 * vec[3]
            - 14.0 * vec[4]
            - 14.0 * vec[5]
            + 40.0
        )
        pred_score = max(0.0, min(100.0, round(raw, 1)))
        pred_level = (
            "SIGNIFICANT_EVIDENCE_GAPS"
            if pred_score < 55.0
            else ("REVIEW_RECOMMENDED" if pred_score < 82.0 else "READY_FOR_REVIEW")
        )
        class_probs = {pred_level: 0.85}
        contributions = {}
        model_backend = "linear-scoring-fallback"

    return {
        "score": pred_score,
        "level": pred_level,
        "class_probabilities": class_probs,
        "contributions": contributions,
        "model_backend": model_backend,
    }
