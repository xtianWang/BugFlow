ORDER = ("open", "in_progress", "resolved", "closed")


def permits(current, proposed):
    return proposed in ORDER and ORDER.index(proposed) >= ORDER.index(current)
