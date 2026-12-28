/**
 * `JSON.rawJSON` and `JSON.isRawJSON`, from the "JSON.parse source text access" proposal, which
 * Node.js has and TypeScript 6's libraries don't.
 */
interface RawJSON {
  readonly rawJSON: string;
}

interface JSON {
  rawJSON(text: string): RawJSON;
  isRawJSON(value: unknown): value is RawJSON;
}
