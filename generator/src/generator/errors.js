'use strict';

// Structured application error types shared by HTTP handlers and generator
// modules so callers receive stable status codes and error identifiers.

class AppError extends Error {
  constructor(status, code, message, details = undefined) {
    super(message);
    this.name = 'AppError';
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

module.exports = { AppError };
