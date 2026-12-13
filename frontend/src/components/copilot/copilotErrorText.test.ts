import { describe, expect, it } from 'vitest';
import { describeCopilotError } from './copilotErrorText';

describe('describeCopilotError', () => {
  it('hides the request details of a timeout', () => {
    expect(describeCopilotError(new Error('Data request timed out after 10000ms for /rows?select=secret'), 'Could not load messages.'))
      .toBe('The request timed out. Check your connection and try again.');
  });

  it('reduces a failed request to its status', () => {
    expect(describeCopilotError(new Error('Data request failed (503): <html>busy</html>'), 'Could not load messages.'))
      .toBe('Could not load messages. (HTTP 503)');
  });

  it('names a network failure', () => {
    expect(describeCopilotError(new TypeError('Failed to fetch'), 'Message could not be sent.'))
      .toBe('Network error. Check your connection and try again.');
  });

  it('keeps messages written for the user', () => {
    expect(describeCopilotError(new Error("This action can't be applied from this page."), 'x'))
      .toBe("This action can't be applied from this page.");
    expect(describeCopilotError(new Error('  '), 'Could not delete the chat.')).toBe('Could not delete the chat.');
    expect(describeCopilotError(undefined, 'Could not delete the chat.')).toBe('Could not delete the chat.');
  });
});
