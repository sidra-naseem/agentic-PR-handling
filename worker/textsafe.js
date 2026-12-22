// NFKC form of text, or null when it is not a string or hides control, format (zero-width, bidi),
// private-use, surrogate or line-separator characters. Mirrors textsafe.py.
export function clean(text) {
  if (typeof text !== "string") return null;
  const t = text.normalize("NFKC");
  return /[\p{Cc}\p{Cf}\p{Co}\p{Cs}\p{Zl}\p{Zp}]/u.test(t) ? null : t;
}
