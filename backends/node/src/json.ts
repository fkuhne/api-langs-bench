/**
 * JSON whose numbers keep their text: JavaScript has one kind of number, so 5.0 would become 5,
 * and a long whole number would lose digits (contract/README.md#the-upstream).
 */

/** A `JSON.parse` reviver that keeps each number JavaScript would write another way as its text. */
export function keepNumbers(_key: string, value: unknown, context?: { source?: string }): unknown {
  const source = context?.source;
  return typeof value === "number" && source !== undefined && String(value) !== source
    ? JSON.rawJSON(source)
    : value;
}

/**
 * A whole number, 0 or more, as `keepNumbers` left it: 5, but not 5.0, "5" or true. One too large
 * for a number to hold exactly is `Infinity`.
 */
export function whole(value: unknown): number | undefined {
  if (typeof value === "number") {
    return Number.isSafeInteger(value) && value >= 0 ? value : undefined;
  }
  return JSON.isRawJSON(value) && /^\d+$/.test(JSON.stringify(value)) ? Infinity : undefined;
}
