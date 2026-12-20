def eligible(reports, task):
    return (all(reports[key]["candidate"][0] > reports[key]["legacy"][0]
                and reports[key]["candidate"][1] >= reports[key]["legacy"][1]
                for key in ["validation", "test", "challenge", "fresh"] + (["queries", "final"] if task == "intent" else []))
            and reports["test"]["candidate"][0] >= .85)
