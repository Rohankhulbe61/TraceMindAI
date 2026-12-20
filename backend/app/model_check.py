"""Offline deployment smoke test. Run explicitly at build time, never on API startup."""
import os


def main():
    os.environ["HF_HUB_OFFLINE"] = "1"
    import spacy
    import torch
    from app.services import ai_models as ai, text_features as tf
    from app.services.embedding_service import encode_texts_batch

    if torch.version.cuda is not None or torch.cuda.is_available():
        raise RuntimeError("CPU-only PyTorch required")
    if not spacy.load("en_core_web_sm")("Case review"):
        raise RuntimeError("spaCy inference failed")
    vec, backend = encode_texts_batch(["Case review"])
    if backend != tf.MODEL or vec.shape != (1, 384):
        raise RuntimeError("Missing local MiniLM model")
    if not ai._baseline() or not tf.load():
        raise RuntimeError("Missing or invalid model files")
    examples = ["I approved this transfer.", "I never approved this transfer.", "Who approved this transfer?"]
    rows = ai.classify_domain_texts("authorization_stance", ai.AUTHORIZATION_STANCE_EXEMPLARS, examples)
    if any(row[3] != tf.VERSION for row in rows):
        raise RuntimeError("Stance inference fell back")
    if [row[0] for row in rows] != ["AFFIRMATIVE", "DENIAL_DISPUTE", "NEUTRAL"]:
        raise RuntimeError("Authorization contrast failed")
    from app.services import selective_text as selective
    for domain, examples, text in (
        ("chronotrace_category", ai.CHRONOTRACE_EXEMPLARS, "The user signed in."),
        ("workflow_stage", ai.WORKFLOW_STAGE_EXEMPLARS, "Payment instructions submitted."),
        ("nl_search_intent", ai.NL_INTENT_EXEMPLARS, "List the payments."),
    ):
        label, _, scores, method = ai.classify_domain_text(domain, examples, text)
        if method != selective.VERSION or label not in examples or abs(sum(scores.values()) - 1) > .001:
            raise RuntimeError(f"Selective inference failed for {domain}")
    print("CPU inference OK", torch.__version__, backend, tf.VERSION)


if __name__ == "__main__":
    main()
