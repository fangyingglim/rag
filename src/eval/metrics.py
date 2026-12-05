def mean(values: list) -> float | None:
    return sum(values) / len(values) if values else None

def precision_at_k(matched_per_rank: list[set], k: int) -> float:
    """
    looks at only the first k ranks, counts how many of them matched something relevant (non-empty set) and divides it by k
    it tells us how much of what we retrieved is useful
    """
    return sum(1 for m in matched_per_rank[:k] if m) / k if k else 0.0

def recall_at_k(matched_per_rank: list[set], k: int, n_relevant: int) -> float:
    """
    calculates the fraction of all relevant files/facts found within the top-k, removing duplicates
    it tells us how much of what is relevant (n_relevant) is found by us
    
    found |= m means "add everything in m into found, except don't add anything that's already there"
    """
    if not n_relevant:
        return 0.0
    found = set()
    for m in matched_per_rank[:k]:
        found |= m
    return len(found) / n_relevant

def reciprocal_rank(matched_per_rank: list[set]) -> float:
    """
    1/rank of the first matching chunk — rewards an early hit but says nothing about whether other relevant facts/files were ever found at all.
    """
    for rank, m in enumerate(matched_per_rank, start=1):
        if m:
            return 1 / rank
    return 0.0

def average_precision(matched_per_rank: list[set], n_relevant: int) -> float:
    """Precision@rank averaged over ranks where a NEW relevant item first appears."""
    if not n_relevant:
        return 0.0
    found, precisions = set(), []
    for rank, m in enumerate(matched_per_rank, start=1):
        new = m - found
        if new:
            found |= new
            precisions.append(len(found) / rank)
    return sum(precisions) / n_relevant if precisions else 0.0