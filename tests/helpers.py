import copy

from flyer.extract import extract

DEMO_BRIEF = ("Make an A5 flyer for a Rotterdam repair café, Saturday 12 June, 10:00–14:00, free entry. "
              "Bring one broken household item.")


def demo_design():
    return copy.deepcopy(extract(DEMO_BRIEF)["design"])


def set_event(design, **fields):
    d = copy.deepcopy(design)
    d["event"].update(fields)
    return d
