"""Post-freeze authorization decisions with scope, questions, and quoted speech."""
import json
from training.stance_audit import audit, ROOT

PROBES = {
    "AFFIRMATIVE": [
        "After initially hesitating, I ultimately approved this invoice.",
        "The controller has now given written permission for release.",
        "Despite the missing attachment, the payment was authorized.",
        "I can confirm that I personally requested this withdrawal.",
        "The customer explicitly consented to the charge in writing.",
        "Release of the funds received my full approval.",
    ],
    "DENIAL": [
        "It wasn't me who authorized that transfer.",
        "Neither director agreed to this payout.",
        "My signature on the instruction was forged.",
        "I approved the draft, but I did not approve the payment.",
        "The client expressly refused permission to debit the account.",
        "I don't recognize this purchase and I contest it.",
    ],
    "NEUTRAL": [
        "The form says 'approved' in the example section only.",
        "No one has checked whether the customer agreed.",
        "The analyst asked if permission had been granted.",
        "Please do not approve this until the bank responds.",
        "A valid file checksum was verified at intake.",
        "If approved tomorrow, the payment will be released.",
    ],
}

SECOND = {
    "AFFIRMATIVE": [
        "The board voted in favor of the disbursement.",
        "Payment was approved after our compliance review.",
        "I personally authorized the second installment, not the first.",
        "Management gave explicit consent to the new terms.",
        "The account owner signed off on the expense.",
    ],
    "DENIAL": [
        "Nobody at our branch authorized those withdrawals.",
        "That order was placed against my wishes.",
        "I specifically declined consent for this renewal.",
        "I deny making either of these purchases.",
        "We never sanctioned this use of our card.",
    ],
    "NEUTRAL": [
        "The invoice will be issued subject to approval.",
        "A reviewer wondered whether the client consented.",
        "The digital certificate was valid at 08:00.",
        "We need a signed decision before moving forward.",
        "The manual lists approved and rejected as possible values.",
    ],
}

if __name__ == "__main__":
    report = audit([(t, label) for label, phrases in PROBES.items() for t in phrases])
    print(report["matrix"], report["metrics"]["macro avg"]["f1-score"])
    (ROOT/"contrasts.json").write_text(json.dumps(report, indent=2))

    second = audit([(t, label) for label, phrases in SECOND.items() for t in phrases])
    print(second["matrix"], second["metrics"]["macro avg"]["f1-score"])
    (ROOT/"contrast-second.json").write_text(json.dumps(second, indent=2))
