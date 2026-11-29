"""Photo looks for the image book: named presets plus fine sliders, applied as a CSS
filter on the website. The uploaded file itself is never changed."""

PRESETS = [("natural", "Natural"), ("warm", "Warm"), ("classic", "Classic"),
           ("cool", "Cool"), ("mono", "Monochrome"), ("vivid", "Vivid")]
EXTRA = {
    "natural": "",
    "warm": "sepia(14%) saturate(108%) hue-rotate(-6deg)",
    "classic": "sepia(24%) contrast(106%) saturate(88%) brightness(104%)",
    "cool": "hue-rotate(8deg) saturate(96%) brightness(102%)",
    "mono": "grayscale(100%) contrast(108%)",
    "vivid": "saturate(132%) contrast(106%)",
}


def clamp(value, default=100):
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(50, min(150, number))


def clean(preset):
    preset = (preset or "").strip().lower()
    return preset if preset in EXTRA else ""


def style(preset, brightness=100, contrast=100, saturation=100):
    parts = [f"brightness({clamp(brightness)}%)", f"contrast({clamp(contrast)}%)",
             f"saturate({clamp(saturation)}%)"]
    extra = EXTRA.get(clean(preset), "")
    if extra:
        parts.append(extra)
    return "filter:" + " ".join(parts)
