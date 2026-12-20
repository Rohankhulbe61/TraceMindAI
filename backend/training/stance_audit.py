"""Evaluate the final consistency decision separately from classifier probabilities."""
import json
from sklearn.metrics import classification_report, confusion_matrix
from app.services.ai_models import AUTHORIZATION_STANCE_EXEMPLARS, classify_domain_texts, extract_nlp_signals
from app.services.consistency_service import _determine_auth_polarity
from training.generate import ROOT

FRESH = {
    "AFFIRMATIVE": ["I approved the vendor change on Monday.", "We explicitly authorized the debit.",
                    "The director signed off on this payment.", "I consented to that wire."],
    "DENIAL": ["The payment was not authorized by us.", "I never consented to that charge.",
               "I did not approve that order. Who did?", "The customer disputed this debit."],
    "NEUTRAL": ["Invoice import finished at noon.", "Approval remains pending at the bank.",
                "The client is seeking written permission.", "Has the supervisor signed off?",
                "Consent is unconfirmed.", "Authorization is still under consideration.",
                "A receipt was uploaded.", "Case note: who authorized this payout?"],
}


def audit(rows):
    texts, truth = zip(*rows)
    clf = classify_domain_texts("authorization_stance", AUTHORIZATION_STANCE_EXEMPLARS, list(texts))
    signals = {t: extract_nlp_signals(t) for t in set(texts)}
    pred = [_determine_auth_polarity(t, label, probs, signals[t])[0]
            for t, (label, _, probs, _) in zip(texts, clf)]
    return dict(metrics=classification_report(truth, pred, output_dict=True, zero_division=0),
                matrix=confusion_matrix(truth, pred, labels=["AFFIRMATIVE", "DENIAL", "NEUTRAL"]).tolist(),
                false_approvals=sum(a != "AFFIRMATIVE" and b == "AFFIRMATIVE" for a, b in zip(truth, pred)))


if __name__ == "__main__":
    data = list(map(json.loads, (ROOT/"stance.jsonl").read_text().splitlines()))
    report = {split: audit([(r["input"], r["label"].replace("DENIAL_DISPUTE", "DENIAL"))
                             for r in data if r["split"] == split]) for split in ("validation", "test")}
    report["fresh"] = audit([(t, k) for k, phrases in FRESH.items() for t in phrases])
    from training.unseen import CASES
    report["independent"] = audit([(case[6], case[5].replace("DENIAL_DISPUTE", "DENIAL"))
                                   for case in CASES])
    for group, result in report.items():
        print(group, result["matrix"], result["metrics"]["macro avg"]["f1-score"])
    (ROOT/"stance-audit.json").write_text(json.dumps(report, indent=2))
