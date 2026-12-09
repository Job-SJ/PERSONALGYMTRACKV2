def line_chart(points, label):
    """Scale dated observations into an SVG view box with a textual alternative."""
    points = list(points)
    if len(points) < 2:
        return None
    start, end = points[0][0], points[-1][0]
    span = max((end - start).days, 1)
    values = [float(value) for _, value in points]
    low, high = min(values), max(values)
    coordinates = [
        f"{8 + 284 * (day - start).days / span:.2f},{36 if high == low else 64 - 56 * (value - low) / (high - low):.2f}"
        for (day, _), value in zip(points, values)
    ]
    return {
        "points": " ".join(coordinates),
        "label": f"{label}, {start:%d %b} to {end:%d %b}. Range {low:g} to {high:g}.",
    }
