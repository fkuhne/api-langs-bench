package io.github.fkuhne.langsbench;

/**
 * An upstream's failure, with the status the API answers it with: 429 (rate-limited), 502
 * (refused), 503 (unavailable) or 504 (timed out) (contract/README.md#errors).
 */
public class ServiceException extends RuntimeException {
  private final int status;

  ServiceException(int status, String detail) {
    super(detail);
    this.status = status;
  }

  int status() {
    return status;
  }

  /** The reason, never null as `getMessage` may be. */
  String detail() {
    return String.valueOf(getMessage());
  }
}
