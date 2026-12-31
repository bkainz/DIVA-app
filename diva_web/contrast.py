"""Exploratory two-group classifier with exactly additive field maps."""

import numpy as np


def contrast(index, labels):
    """Leave a specimen out of both class means before predicting its slide.

    Each slide contributes a mean of unit field features. Repeated slides in a
    specimen share one vote in the training means and in the descriptive AUC.
    No preprocessing is learned from held-out specimens.
    """
    if (
        not isinstance(labels, list)
        or len(labels) != len(index.items)
        or len(labels) > 256
    ):
        raise ValueError("Invalid group assignments")
    groups, values = {}, {}
    for i, (item, label) in enumerate(zip(index.items, labels)):
        if type(label) is not int or label not in (-1, 0, 1):
            raise ValueError("Expected -1, 0 or 1")
        key = ("specimen", item.specimen) if item.specimen else ("slide", i)
        groups.setdefault(key, []).append(i)
        if label and values.setdefault(key, label) != label:
            raise ValueError("Conflicting specimen labels")
    if min(list(values.values()).count(sign) for sign in (-1, 1)) < 2:
        raise ValueError("At least two independent groups per class required")
    x = np.array([a.mean(axis=0, dtype=np.float64) for a in index.raw])
    anchors = {key: x[[i for i in groups[key] if labels[i]]].mean(0) for key in values}
    totals = {
        s: np.sum([a for k, a in anchors.items() if values[k] == s], axis=0)
        for s in (-1, 1)
    }
    folds, results = [], [None] * len(labels)
    for key, slides in groups.items():
        means = []
        for sign in (-1, 1):
            exclude = values.get(key) == sign
            count = list(values.values()).count(sign) - int(exclude)
            means.append((totals[sign] - (anchors[key] if exclude else 0)) / count)
        a, b = means
        direction = b - a
        intercept = float((a + b) @ direction) / 2
        for i in slides:
            scores = np.asarray(index.raw[i] @ direction - intercept, np.float64)
            results[i] = {"margin": float(scores.mean()), "scores": scores.tolist()}
        if key in values:
            margins = [results[i]["margin"] for i in slides if labels[i]]
            folds.append((values[key], float(np.mean(margins))))
    diff = [u - v for s, u in folds if s == 1 for t, v in folds if t == -1]
    auc = float(np.mean([(d > 0) + 0.5 * (d == 0) for d in diff]))
    limit = float(
        np.percentile(np.abs(np.concatenate([r["scores"] for r in results])), 98)
    )
    return {
        "slides": results,
        "auc": auc,
        "groups": len(folds),
        "limit": max(limit, 1e-8),
    }
