import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type MutableRefObject,
  type RefObject,
  type SetStateAction
} from 'react';
import { LoaderCircle, Plus, Send, Square } from 'lucide-react';
import { CopilotAttachmentTray } from './CopilotAttachmentTray';
import type { CopilotUploadedAttachment } from './ProjectCopilotModal';
import { isCopilotImage } from '../../api/copilotApi';
import type { InputHistoryNav } from './copilotInputHistory';
import { nextInputHistoryNav, shouldNavigateHistory } from './copilotInputHistory';
import { fuzzyRank } from '../../utils/fuzzyScore';
import { useCopilotKeymap } from './useCopilotKeymap';
import { requestCopilotCompletions } from '../../api/copilotApi';
import type { ProjectCopilotMessage } from '../../types/models';
import { buildCopilotConversationContext } from './copilotConversationContext';
import { completionCacheKey, createCompletionCache, type CopilotCompletionCache } from './copilotCompletionCache';
import type { CopilotDraftStore } from './copilotDraftStore';
import { useCopilotDraft } from './copilotDraftStore';
import './CopilotComposer.css';

export interface CopilotComposerDraftProps {
  store: CopilotDraftStore;
  textareaRef: RefObject<HTMLTextAreaElement | null>;
  onDraftPersist: (value: string) => void;
  historyNavRef: MutableRefObject<InputHistoryNav | null>;
  inputHistoryRef: MutableRefObject<string[]>;
}

export interface CopilotComposerCompletionProps {
  completionEnabled: boolean;
  contextType: string;
  currentUserId: string;
  currentUsername: string;
  contextPayloadRef: MutableRefObject<Record<string, unknown>>;
  conversationRef: MutableRefObject<ProjectCopilotMessage[]>;
}

export interface CopilotComposerAttachmentsProps {
  uploadedAttachments: CopilotUploadedAttachment[];
  onRemoveAttachment: (attachmentId: string) => void;
  onAddFiles: (files: FileList | File[]) => void;
  plusMenuRef: RefObject<HTMLDivElement | null>;
  isPlusMenuOpen: boolean;
  setPlusMenuOpen: Dispatch<SetStateAction<boolean>>;
  fileInputRef: RefObject<HTMLInputElement | null>;
}

export interface CopilotComposerTurnProps {
  isSending: boolean;
  applyingActionKey: string | null;
  bulkAction: 'apply' | 'cancel' | null;
  onCancelSending: () => void;
  sendMessageAction: (overrideContent?: string) => Promise<void>;
}

interface CopilotComposerProps {
  draft: CopilotComposerDraftProps;
  completion: CopilotComposerCompletionProps;
  attachments: CopilotComposerAttachmentsProps;
  turn: CopilotComposerTurnProps;
}

const COMPLETION_DEBOUNCE_MS = 900;
const COMPLETION_MIN_DRAFT_CHARS = 2;
const COMPLETION_CONTEXT_MESSAGES = 4;
const COMPLETION_FAILURE_LIMIT = 3;
const COMPLETION_BACKOFF_MS = 60_000;

export function CopilotComposer({
  draft: draftGroup,
  completion: completionGroup,
  attachments,
  turn
}: CopilotComposerProps) {
  const {
    store: draftStore,
    textareaRef,
    onDraftPersist,
    historyNavRef,
    inputHistoryRef
  } = draftGroup;
  const {
    completionEnabled,
    contextType,
    currentUserId,
    currentUsername,
    contextPayloadRef,
    conversationRef
  } = completionGroup;
  const {
    uploadedAttachments,
    onRemoveAttachment,
    onAddFiles,
    plusMenuRef,
    isPlusMenuOpen,
    setPlusMenuOpen,
    fileInputRef
  } = attachments;
  const {
    isSending,
    applyingActionKey,
    bulkAction,
    onCancelSending,
    sendMessageAction
  } = turn;

  const draft = useCopilotDraft(draftStore);
  const setDraft = useCallback((value: string) => draftStore.set(value), [draftStore]);
  const onDraftPersistRef = useRef(onDraftPersist);
  onDraftPersistRef.current = onDraftPersist;

  useEffect(() => {
    return draftStore.subscribe((value) => onDraftPersistRef.current(value));
  }, [draftStore]);

  const [mentionCaret, setMentionCaret] = useState(0);
  const [mentionActiveIndex, setMentionActiveIndex] = useState(0);
  const [mentionDismissedDraft, setMentionDismissedDraft] = useState<string | null>(null);
  const [completions, setCompletions] = useState<string[]>([]);
  const [completionPickerIndex, setCompletionPickerIndex] = useState<number | null>(null);
  const ghostOverlayInnerRef = useRef<HTMLDivElement | null>(null);
  const completionTimerRef = useRef<number | null>(null);
  const completionAbortRef = useRef<AbortController | null>(null);
  const completionTokenRef = useRef(0);
  const completionCacheRef = useRef<CopilotCompletionCache | null>(null);
  const completionFailuresRef = useRef(0);
  const completionBackoffUntilRef = useRef(0);
  const [caretAtEnd, setCaretAtEnd] = useState(true);
  const isBusy = Boolean(isSending || applyingActionKey || bulkAction);

  const attachmentMentionState = useMemo(() => {
    if (uploadedAttachments.length === 0) return null;
    if (mentionDismissedDraft === draft) return null;
    const caret = Math.max(0, Math.min(mentionCaret, draft.length));
    const beforeCaret = draft.slice(0, caret);
    const asciiAtIndex = beforeCaret.lastIndexOf('@');
    const fullwidthAtIndex = beforeCaret.lastIndexOf('＠');
    const atIndex = Math.max(asciiAtIndex, fullwidthAtIndex);
    if (atIndex < 0) return null;
    const prefix = atIndex > 0 ? beforeCaret[atIndex - 1] : '';
    if (prefix && !/\s|[(\[{,;:]/.test(prefix)) return null;
    const query = beforeCaret.slice(atIndex + 1);
    if (/[\r\n\t]/.test(query)) return null;
    if (query.includes('  ')) return null;
    const normalizedQuery = query.trim().toLowerCase();
    const options = normalizedQuery
      ? fuzzyRank(uploadedAttachments, normalizedQuery, (attachment) => attachment.name).slice(0, 6)
      : uploadedAttachments.slice(0, 6);
    if (options.length === 0) return null;
    return { start: atIndex, end: caret, query, options };
  }, [draft, mentionCaret, mentionDismissedDraft, uploadedAttachments]);

  useEffect(() => {
    if (!attachmentMentionState) {
      setMentionActiveIndex(0);
      return;
    }
    setMentionActiveIndex((index) => Math.min(index, attachmentMentionState.options.length - 1));
  }, [attachmentMentionState]);

  const syncMentionCaretFromTextarea = useCallback(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    setMentionDismissedDraft(null);
    const caret = textarea.selectionStart ?? textarea.value.length;
    setMentionCaret(caret);
    setCaretAtEnd(caret === textarea.value.length);
  }, [textareaRef]);

  const completion = completions[0] || '';

  const acceptCompletion = useCallback((suffix: string) => {
    if (!suffix) return;
    const current = draftStore.get();
    const next = `${current}${suffix}`;
    setCompletions([]);
    setCompletionPickerIndex(null);
    historyNavRef.current = null;
    draftStore.set(next);
    setMentionCaret(next.length);
    setCaretAtEnd(true);
    window.requestAnimationFrame(() => {
      textareaRef.current?.focus({ preventScroll: true });
      textareaRef.current?.setSelectionRange(next.length, next.length);
    });
  }, [draftStore, historyNavRef, textareaRef]);

  useEffect(() => {
    if (completionTimerRef.current !== null) {
      window.clearTimeout(completionTimerRef.current);
      completionTimerRef.current = null;
    }
    completionAbortRef.current?.abort();
    completionAbortRef.current = null;
    setCompletions([]);
    setCompletionPickerIndex(null);

    if (!completionEnabled || isBusy || attachmentMentionState || !caretAtEnd) {
      return;
    }
    const snapshot = draft;
    if (snapshot.trim().length < COMPLETION_MIN_DRAFT_CHARS) return;
    if (Date.now() < completionBackoffUntilRef.current) return;
    const cache = completionCacheRef.current ?? (completionCacheRef.current = createCompletionCache());
    const cacheKey = completionCacheKey({ contextType, userId: currentUserId, draft: snapshot });
    const cached = cache.get(cacheKey);
    if (cached) {
      setCompletions(cached);
      return;
    }
    const token = ++completionTokenRef.current;
    completionTimerRef.current = window.setTimeout(() => {
      completionTimerRef.current = null;
      const controller = new AbortController();
      completionAbortRef.current = controller;
      const conversationContext = buildCopilotConversationContext(
        conversationRef.current.slice(-COMPLETION_CONTEXT_MESSAGES)
      );
      const enrichedPayload = { ...contextPayloadRef.current, copilot_conversation: conversationContext };
      void requestCopilotCompletions(
        { contextType, contextPayload: enrichedPayload, userId: currentUserId, username: currentUsername, content: snapshot },
        controller.signal
      ).then((ranked) => {
        if (token !== completionTokenRef.current || controller.signal.aborted) return;
        if (ranked === null) {
          completionFailuresRef.current += 1;
          if (completionFailuresRef.current >= COMPLETION_FAILURE_LIMIT) {
            completionBackoffUntilRef.current = Date.now() + COMPLETION_BACKOFF_MS;
          }
          return;
        }
        completionFailuresRef.current = 0;
        cache.put(cacheKey, ranked);
        if (ranked.length > 0 && draftStore.get() === snapshot) setCompletions(ranked);
      });
    }, COMPLETION_DEBOUNCE_MS);
    return () => {
      if (completionTimerRef.current !== null) {
        window.clearTimeout(completionTimerRef.current);
        completionTimerRef.current = null;
      }
      completionAbortRef.current?.abort();
      completionAbortRef.current = null;
    };
  }, [attachmentMentionState, caretAtEnd, completionEnabled, contextType, conversationRef, currentUserId, currentUsername, contextPayloadRef, draft, draftStore, isBusy]);

  useEffect(() => () => {
    completionAbortRef.current?.abort();
  }, []);

  const resizeComposer = useCallback(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.style.height = 'auto';
    textarea.style.height = `${Math.min(textarea.scrollHeight, 220)}px`;
  }, [textareaRef]);

  useEffect(() => {
    resizeComposer();
  }, [draft, resizeComposer]);

  const syncGhostScroll = useCallback(() => {
    const inner = ghostOverlayInnerRef.current;
    const textarea = textareaRef.current;
    if (inner && textarea) {
      inner.style.transform = `translateY(${-textarea.scrollTop}px)`;
    }
  }, [textareaRef]);

  const applyHistoryValue = useCallback((value: string) => {
    draftStore.set(value);
    setMentionCaret(value.length);
    setCaretAtEnd(true);
    window.requestAnimationFrame(() => {
      const textarea = textareaRef.current;
      if (!textarea) return;
      textarea.focus({ preventScroll: true });
      textarea.setSelectionRange(value.length, value.length);
    });
  }, [draftStore, textareaRef]);

  const insertAttachmentMentionAtCaret = useCallback((attachment: CopilotUploadedAttachment) => {
    const state = attachmentMentionState;
    const textarea = textareaRef.current;
    const fallbackCaret = textarea?.selectionStart ?? draft.length;
    const start = state?.start ?? fallbackCaret;
    const end = state?.end ?? fallbackCaret;
    const mention = `@${attachment.name}`;
    const suffix = draft.slice(end);
    const needsSpace = suffix.length === 0 || !/^\s/.test(suffix);
    const nextDraft = `${draft.slice(0, start)}${mention}${needsSpace ? ' ' : ''}${suffix}`;
    const nextCaret = start + mention.length + (needsSpace ? 1 : 0);
    draftStore.set(nextDraft);
    setMentionDismissedDraft(null);
    setMentionCaret(nextCaret);
    setCaretAtEnd(nextCaret === nextDraft.length);
    if (typeof window !== 'undefined') {
      window.requestAnimationFrame(() => {
        textareaRef.current?.focus({ preventScroll: true });
        textareaRef.current?.setSelectionRange(nextCaret, nextCaret);
      });
    }
  }, [attachmentMentionState, draft, draftStore, textareaRef]);

  const insertAttachmentMention = useCallback((attachment: CopilotUploadedAttachment) => {
    const mention = `@${attachment.name}`;
    const prev = draftStore.get();
    if (!prev.includes(mention)) {
      const separator = prev.trim() ? ' ' : '';
      draftStore.set(`${prev}${separator}${mention}`);
    }
    window.requestAnimationFrame(() => {
      textareaRef.current?.focus({ preventScroll: true });
      syncMentionCaretFromTextarea();
    });
  }, [draftStore, syncMentionCaretFromTextarea, textareaRef]);

  const handleComposerKeyDown = useCopilotKeymap({
    mentionState: attachmentMentionState,
    mentionActiveIndex,
    setMentionActiveIndex,
    insertMention: (option) => insertAttachmentMentionAtCaret(option as CopilotUploadedAttachment),
    dismissMention: () => { setMentionDismissedDraft(draft); setMentionCaret(-1); },
    completion,
    completions,
    completionPickerIndex,
    setCompletionPickerIndex,
    setCompletions,
    acceptCompletion,
    shouldNavigateHistory,
    nextHistory: (dir: 'up' | 'down') => {
      const result = nextInputHistoryNav(inputHistoryRef.current, historyNavRef.current, draft, dir);
      if (result) historyNavRef.current = result.nav;
      return result ? { value: result.value } : null;
    },
    applyHistoryValue,
    draft,
    sendMessage: sendMessageAction,
  });

  return (
    <div className="copilot-composer">
      <div className="copilot-input-shell">
        <CopilotAttachmentTray
          attachments={uploadedAttachments}
          onInsert={insertAttachmentMention}
          onRemove={onRemoveAttachment}
        />
        {attachmentMentionState ? (
          <div
            className="copilot-mention-menu"
            role="listbox"
            id="copilot-mention-listbox"
            aria-label="Attached files"
          >
            {attachmentMentionState.options.map((attachment, index) => (
              <button
                key={attachment.id}
                id={`copilot-mention-option-${index}`}
                className={`copilot-mention-option${index === mentionActiveIndex ? ' active' : ''}`}
                type="button"
                role="option"
                aria-selected={index === mentionActiveIndex}
                onMouseDown={(event) => {
                  event.preventDefault();
                  insertAttachmentMentionAtCaret(attachment);
                }}
              >
                <span className="copilot-mention-file-icon">@</span>
                <span className="copilot-mention-file-text">
                  <strong>{attachment.name}</strong>
                  <small>{Math.max(1, Math.round(attachment.size / 1024))} KB</small>
                </span>
              </button>
            ))}
          </div>
        ) : null}
        <div className="copilot-input-row">
          <div className="copilot-plus-wrap" ref={plusMenuRef as RefObject<HTMLDivElement>}>
            {isPlusMenuOpen ? (
              <div className="copilot-plus-menu">
                <button
                  className="copilot-plus-menu-item"
                  type="button"
                  onClick={() => {
                    setPlusMenuOpen(false);
                    fileInputRef.current?.click();
                  }}
                >
                  <Plus size={15} />
                  <span>Add attachment</span>
                </button>
              </div>
            ) : null}
            <button
              className="copilot-attach-btn"
              type="button"
              onClick={() => setPlusMenuOpen((prev) => !prev)}
              disabled={Boolean(isSending || applyingActionKey || bulkAction)}
              aria-label="Add attachment"
              title="Add attachment"
            >
              <Plus size={16} />
            </button>
          </div>
          <input
            ref={fileInputRef as RefObject<HTMLInputElement>}
            className="copilot-file-input"
            type="file"
            multiple
            accept=".pdb,.ent,.cif,.mmcif,.sdf,.sd,.mol2,.mol,.txt,.csv,.tsv,.png,.jpg,.jpeg,.webp,.gif"
            onChange={(event) => {
              if (event.target.files) onAddFiles(event.target.files);
              event.currentTarget.value = '';
            }}
          />
          <div className="copilot-input-wrap">
            {completionPickerIndex !== null && completions.length > 0 ? (
              <div className="copilot-mention-menu copilot-completion-menu" role="listbox" id="copilot-completion-listbox" aria-label="Suggested completions">
                {completions.map((suffix, index) => (
                  <button
                    key={`${index}-${suffix}`}
                    id={`copilot-completion-option-${index}`}
                    type="button"
                    role="option"
                    aria-selected={index === completionPickerIndex}
                    className={`copilot-mention-option${index === completionPickerIndex ? ' active' : ''}`}
                    onMouseDown={(event) => {
                      event.preventDefault();
                      acceptCompletion(suffix);
                    }}
                  >
                    <span className="copilot-mention-file-icon">↵</span>
                    <span className="copilot-mention-file-text">
                      <strong>{draft}</strong>
                      <small>{suffix}</small>
                    </span>
                  </button>
                ))}
              </div>
            ) : null}
            {completion ? (
              <div className="copilot-ghost-overlay" aria-hidden="true">
                <div className="copilot-ghost-overlay-inner" ref={ghostOverlayInnerRef as RefObject<HTMLDivElement>}>
                  <span className="copilot-ghost-spacer">{draft}</span>
                  <span className="copilot-ghost-suffix">{completion}</span>
                </div>
              </div>
            ) : null}
            <textarea
              ref={textareaRef as RefObject<HTMLTextAreaElement>}
              value={draft}
              rows={1}
              role="combobox"
              aria-controls={attachmentMentionState ? 'copilot-mention-listbox' : 'copilot-completion-listbox'}
              aria-expanded={Boolean(attachmentMentionState) || completionPickerIndex !== null}
              aria-autocomplete="list"
              aria-activedescendant={
                attachmentMentionState && attachmentMentionState.options[mentionActiveIndex]
                  ? `copilot-mention-option-${mentionActiveIndex}`
                  : completionPickerIndex !== null
                    ? `copilot-completion-option-${completionPickerIndex}`
                    : undefined
              }
              onChange={(event) => {
                setDraft(event.target.value);
                historyNavRef.current = null;
                setMentionDismissedDraft(null);
                setMentionCaret(event.target.selectionStart ?? event.target.value.length);
                if (typeof window !== 'undefined') {
                  window.requestAnimationFrame(syncMentionCaretFromTextarea);
                }
              }}
              onKeyDown={handleComposerKeyDown}
              onInput={() => {
                if (typeof window !== 'undefined') {
                  window.requestAnimationFrame(syncMentionCaretFromTextarea);
                }
              }}
              onFocus={syncMentionCaretFromTextarea}
              onClick={syncMentionCaretFromTextarea}
              onSelect={syncMentionCaretFromTextarea}
              onKeyUp={(event) => {
                if (event.key === 'Escape') return;
                syncMentionCaretFromTextarea();
              }}
              onScroll={syncGhostScroll}
              onPaste={(event) => {
                const images = Array.from(event.clipboardData.files).filter(isCopilotImage);
                if (images.length === 0) return;
                event.preventDefault();
                onAddFiles(images);
              }}
              placeholder="Type a message…"
              readOnly={Boolean(isSending || applyingActionKey || bulkAction)}
            />
          </div>
          <button
            className={`copilot-send-btn${isSending ? ' is-sending' : ''}`}
            type="button"
            onClick={isSending ? onCancelSending : () => void sendMessageAction()}
            onMouseDown={(event) => event.preventDefault()}
            disabled={!isSending && Boolean(applyingActionKey || bulkAction || !draft.trim())}
            aria-label={isSending ? 'Stop' : 'Send'}
            title={isSending ? 'Stop' : 'Send'}
          >
            {isSending ? (
              <>
                <LoaderCircle size={15} className="spin copilot-send-spin" />
                <Square size={13} className="copilot-send-stop" />
              </>
            ) : (
              <Send size={15} />
            )}
          </button>
        </div>
      </div>
    </div>
  );
}
