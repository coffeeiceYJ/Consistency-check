"""Evaluation helpers: labels are read by evaluators, never passed to providers."""
def classification_metrics(predicted, expected, universe=None):
    predicted, expected = set(predicted), set(expected)
    tp, fp, fn = len(predicted & expected), len(predicted - expected), len(expected - predicted)
    precision = tp / (tp + fp) if tp + fp else 0.
    recall = tp / (tp + fn) if tp + fn else 0.
    result = {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall,
              "f1": 2*precision*recall/(precision+recall) if precision+recall else 0.}
    if universe is not None:
        tn = len(set(universe) - predicted - expected)
        result.update(tn=tn, false_positive_rate=fp/(fp+tn) if fp+tn else 0.)
    return result


def top_k_recall(retrievals, gold_links):
    actual = {(r["requirement_id"], c["element_id"]) for r in retrievals for c in r["candidates"]}
    gold = set(gold_links)
    return len(actual & gold) / len(gold) if gold else 0.


def hallucination_rate(candidates, unsupported_ids):
    ids = {c["id"] for c in candidates}
    return len(ids & set(unsupported_ids)) / len(ids) if ids else 0.
