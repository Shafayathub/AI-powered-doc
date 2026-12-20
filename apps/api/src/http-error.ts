/**
 * An error with an HTTP status whose message is shown to the client, for 5xx too (e.g. "the
 * queue is unavailable; try again shortly"). Never put internals or secrets in the message;
 * unexpected errors are reported as a generic "Internal server error" instead.
 */
export class HttpError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = 'HttpError';
  }
}
