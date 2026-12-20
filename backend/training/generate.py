"""Seeded synthetic investigations. Only the input field is exposed to estimators."""
import argparse
import hashlib
import json
import random
from pathlib import Path

from training.language import BANKS as TEXT, phrase

ROOT = Path(__file__).parent / "generated" / "v2"
LIMITS = dict(correlation=100000, entity=100000, event=50000, stance=30000,
              anomaly=100000, intent=20000, readiness=10000, workflow=30000)
FAMILIES = {
    "phishing": "forwarded a link", "takeover": "signed in", "bec": "requested new bank details",
    "unauthorized_payment": "released a payment", "insider": "copied payroll files",
    "exfiltration": "uploaded an archive", "intrusion": "opened a remote session",
    "vpn": "renewed a VPN lease", "ransomware": "renamed a batch of files",
    "admin": "rotated backup keys", "finance": "approved an invoice",
}


def sample(task, i, rng):
    # Disjoint scenario variants and case namespaces across all tasks.
    group = i % 10
    split, variant = (("test", 2) if group == 9 else ("validation", 1) if group == 8 else ("train", 0))
    pool = (list(FAMILIES)[:7], list(FAMILIES)[7:9], list(FAMILIES)[9:])[variant]
    family = pool[(i // 10 + group) % len(pool)]
    case = f"{variant}-{i}"
    org = f"org{variant}{rng.randrange(1000)}.test"
    name = rng.choice(["lina", "arun", "jules", "dana", "li"]) + "." + rng.choice(["roy", "chen", "lee"])
    user = name + "@" + org
    ref = rng.randrange(10000, 99999)
    action = FAMILIES[family]
    if task in TEXT:
        label = rng.choice(list(TEXT[task]))
        x = phrase(task, label, variant, rng, ref)
    elif task == "readiness":
        x = {k: rng.random() for k in ("coverage", "sources", "time", "review", "corroboration")}
        x["critical_gaps"] = rng.choice([0, 0, 1, 2])
        label = int(not x["critical_gaps"] and sum(x.values()) >= 2.5)
    elif task == "anomaly":
        label = int(rng.random() < .08)
        x = dict(host=f"host-{rng.randrange(8)}", user=user, delay=rng.expovariate(.01 if label else .2),
                 volume=rng.lognormvariate(5 if label else 3, 1))
    else:
        same = rng.random() < .5
        alias = rng.choice([user, name[0]+name[name.index("."):]+"@"+org, name.replace(".", "_")+"@"+org])
        other = rng.choice([name+"@elsewhere.test", "kai."+name.split(".")[1]+"@"+org, name+"2@"+org])
        if task == "entity":
            label = "identity" if same else rng.choice(["distinct", "shared_ip", "ownership"])
            x = dict(left=user, right=alias if same else name if label == "ownership" else other,
                     shared_ip=label == "shared_ip" or rng.random() < .35)
        else:
            label = int(same)
            x = dict(left=user, right=alias if same else rng.choice([user, other]),
                     a=ref, b=None if rng.random() < .22 else ref if same or rng.random() < .1 else ref+1,
                     session=rng.random() < (.75 if same else .12),
                     independent=rng.random() < .8, skew=rng.choice([0, 0, -300, 90]),
                     delay=rng.expovariate(.04 if same else .004),
                     text=action, response=action if rng.random() < .65 else FAMILIES[rng.choice(pool)])
    return dict(case=case, family=family, generator=variant, split=split, input=x, label=label)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", choices=["dev", "standard", "full"], default="dev")
    parser.add_argument("--seed", type=int, default=73)
    for key in LIMITS:
        parser.add_argument("--"+key, type=int)
    args = parser.parse_args()
    ROOT.mkdir(exist_ok=True, parents=True)
    manifest = dict(version=2, seed=args.seed, families=list(FAMILIES), tasks={})
    for task, limit in LIMITS.items():
        n = getattr(args, task)
        if n is None:
            n = {"dev": 1000, "standard": limit//10, "full": limit}[args.profile]
        if not 0 <= n <= limit:
            parser.error(task)
        rng = random.Random(f"{args.seed}-{task}")
        digest = hashlib.sha256()
        counts = {}
        with (ROOT / (task+".jsonl")).open("wb") as stream:
            for i in range(n):
                row = sample(task, i, rng)
                dist = counts.setdefault(row["split"], {})
                key = str(row["label"])
                dist[key] = dist.get(key, 0)+1
                raw = (json.dumps(row, sort_keys=True)+"\n").encode()
                stream.write(raw)
                digest.update(raw)
        manifest["tasks"][task] = dict(count=n, labels=counts, sha256=digest.hexdigest())
    (ROOT/"manifest.json").write_text(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
