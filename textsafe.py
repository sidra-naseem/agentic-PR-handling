"""Text hygiene for anything stored or compared: NFKC form, and no hidden characters."""
import unicodedata

HIDDEN = {"Cc", "Cf", "Co", "Cs", "Zl", "Zp"}  # control, format (zero-width, bidi), private use, surrogate, separators


def clean(text):
    """NFKC form of text, or None if it is not a string or hides a control or invisible character."""
    if not isinstance(text, str):
        return None
    text = unicodedata.normalize("NFKC", text)
    return None if any(unicodedata.category(ch) in HIDDEN for ch in text) else text
