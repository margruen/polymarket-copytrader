def reconcile_position(
    reconstructed: float, snapshot: float, tolerance: float
) -> bool:
    """True if feed-reconstructed position matches the snapshot within tolerance.

    tolerance is a fraction of the snapshot magnitude (with a small absolute
    floor so a zero snapshot still tolerates tiny reconstructed noise).
    """
    allowed = max(abs(snapshot) * tolerance, 1e-6)
    return abs(reconstructed - snapshot) <= allowed
