import { useEffect, useRef, useState } from 'react';
import type { MouseEvent, RefObject } from 'react';
import { ArrowLeft, ChevronDown, Download, LoaderCircle, RefreshCcw, Save, Square } from 'lucide-react';
import { RunPlayIcon } from './RunPlayIcon';
import { RunOptionsMenu } from './RunOptionsMenu';
import { useMenuKeyboard } from './useMenuKeyboard';

export interface ProjectHeaderActionsProps {
  taskHistoryPath: string;
  onOpenTaskHistory: (event: MouseEvent<HTMLElement>) => void;
  onDownloadResult: () => void;
  onDownloadWorkspace: () => void;
  canDownloadResult: boolean;
  isWorkspaceExportAvailable: boolean;
  isDownloadingResult?: boolean;
  saveDraftAction: () => void;
  isEditable: boolean;
  isSaving: boolean;
  hasUnsavedChanges: boolean;
  onReset: () => void;
  isLoading: boolean;
  isSubmitting: boolean;
  isRunSubmitting: boolean;
  runActionRef: RefObject<HTMLDivElement>;
  topRunButtonRef: RefObject<HTMLButtonElement>;
  runAction: () => void;
  isRunDisabled: boolean;
  runBlockedReason: string;
  workflowRunLabel: string;
  isRunRedirecting: boolean;
  isRunMenuAllowed: boolean;
  isRunMenuOpen: boolean;
  onRunMenuOpenChange: (open: boolean) => void;
  onRestoreSavedDraft: () => void;
  onRunCurrentDraft: () => void;
  isRunActionVisible?: boolean;
  isStopActionVisible?: boolean;
  isStopSubmitting?: boolean;
  isStopDisabled?: boolean;
  stopTitle?: string;
  stopAction?: () => void;
}

export function ProjectHeaderActions({
  onOpenTaskHistory,
  onDownloadResult,
  onDownloadWorkspace,
  isDownloadingResult = false,
  canDownloadResult,
  isWorkspaceExportAvailable,
  saveDraftAction,
  isEditable,
  isSaving,
  hasUnsavedChanges,
  onReset,
  isLoading,
  isSubmitting,
  isRunSubmitting,
  runActionRef,
  topRunButtonRef,
  runAction,
  isRunDisabled,
  runBlockedReason,
  workflowRunLabel,
  isRunRedirecting,
  isRunMenuAllowed,
  isRunMenuOpen,
  onRunMenuOpenChange,
  onRestoreSavedDraft,
  onRunCurrentDraft,
  isRunActionVisible = true,
  isStopActionVisible = false,
  isStopSubmitting = false,
  isStopDisabled = false,
  stopTitle = '',
  stopAction
}: ProjectHeaderActionsProps) {
  const [downloadMenuOpen, setDownloadMenuOpen] = useState(false);
  const downloadMenuRef = useRef<HTMLDivElement | null>(null);
  const downloadTriggerRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!downloadMenuOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (downloadMenuRef.current?.contains(event.target as Node)) return;
      setDownloadMenuOpen(false);
    };
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [downloadMenuOpen]);

  useEffect(() => {
    if (!canDownloadResult || isDownloadingResult) {
      setDownloadMenuOpen(false);
    }
  }, [canDownloadResult, isDownloadingResult]);

  const downloadMenu = useMenuKeyboard({
    open: downloadMenuOpen,
    onOpen: () => setDownloadMenuOpen(true),
    onClose: () => setDownloadMenuOpen(false),
    triggerRef: downloadTriggerRef
  });
  const runMenu = useMenuKeyboard({
    open: isRunMenuOpen,
    onOpen: () => onRunMenuOpenChange(true),
    onClose: () => onRunMenuOpenChange(false),
    triggerRef: topRunButtonRef
  });

  const runLabel =
    isRunSubmitting
      ? 'Submitting'
      : isRunRedirecting
        ? 'Opening task history'
        : runBlockedReason || (hasUnsavedChanges ? `${workflowRunLabel} · unsaved changes` : workflowRunLabel);

  return (
    <div className="row gap-8 page-header-actions">
      <button
        type="button"
        className="task-row-action-btn"
        onClick={onOpenTaskHistory}
        title="Back to task list"
        aria-label="Back to task list"
      >
        <ArrowLeft size={14} />
      </button>
      <div className="download-action" ref={downloadMenuRef} onKeyDown={downloadMenu.onContainerKeyDown}>
        <button
          ref={downloadTriggerRef}
          type="button"
          className="task-row-action-btn task-row-action-btn-menu"
          onClick={(event) => {
            downloadMenu.onTriggerClick(event);
            setDownloadMenuOpen((open) => !open);
          }}
          onKeyDown={downloadMenu.onTriggerKeyDown}
          disabled={!canDownloadResult || isDownloadingResult}
          title={isDownloadingResult ? 'Downloading…' : 'Download'}
          aria-label={isDownloadingResult ? 'Downloading…' : 'Download'}
          aria-busy={isDownloadingResult}
          aria-haspopup="menu"
          aria-expanded={downloadMenuOpen}
        >
          {isDownloadingResult ? (
            <LoaderCircle size={14} className="spin" />
          ) : (
            <>
              <Download size={14} />
              <ChevronDown size={12} className="download-action-chevron" />
            </>
          )}
        </button>
        {downloadMenuOpen && (
          <div className="download-action-menu" role="menu" aria-label="Download options" {...downloadMenu.menuProps}>
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              className="download-action-item"
              onClick={() => downloadMenu.activateItem(() => {
                setDownloadMenuOpen(false);
                onDownloadWorkspace();
              })}
              disabled={!isWorkspaceExportAvailable}
            >
              <span className="download-action-item-title">V-Bio workspace (.vbio)</span>
              <span className="download-action-item-sub">
                {isWorkspaceExportAvailable ? 'Inputs, settings and results; re-open it any time' : 'Available once the run has finished'}
              </span>
            </button>
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              className="download-action-item"
              onClick={() => downloadMenu.activateItem(() => {
                setDownloadMenuOpen(false);
                onDownloadResult();
              })}
            >
              <span className="download-action-item-title">Results (.zip)</span>
              <span className="download-action-item-sub">Raw engine output</span>
            </button>
          </div>
        )}
      </div>
      <button
        className="task-row-action-btn"
        type="button"
        onClick={saveDraftAction}
        disabled={!isEditable || isSaving || !hasUnsavedChanges}
        title={isSaving ? 'Saving draft' : hasUnsavedChanges ? 'Save draft' : 'Draft saved'}
        aria-label={isSaving ? 'Saving draft' : hasUnsavedChanges ? 'Save draft' : 'Draft saved'}
      >
        {isSaving ? <LoaderCircle size={14} className="spin" /> : <Save size={14} />}
      </button>
      <button
        type="button"
        className="task-row-action-btn"
        onClick={onReset}
        disabled={isLoading || isSaving || isSubmitting || !hasUnsavedChanges}
        title={hasUnsavedChanges ? 'Discard unsaved edits' : 'No unsaved edits'}
        aria-label={hasUnsavedChanges ? 'Discard unsaved edits' : 'No unsaved edits'}
      >
        <RefreshCcw size={14} />
      </button>
      {isStopActionVisible ? (
        <button
          type="button"
          className="task-row-action-btn"
          onClick={stopAction}
          disabled={isStopDisabled || !stopAction}
          title={stopTitle}
          aria-label={stopTitle || 'Stop run'}
        >
          {isStopSubmitting ? <LoaderCircle size={14} className="spin" /> : <Square size={14} />}
        </button>
      ) : null}
      {isRunActionVisible ? (
        <div className="run-action" ref={runActionRef} onKeyDown={runMenu.onContainerKeyDown}>
          <button
            className="task-row-action-btn task-row-action-btn-primary"
            type="button"
            ref={topRunButtonRef}
            onClick={(event) => {
              runMenu.onTriggerClick(event);
              runAction();
            }}
            onKeyDown={runMenu.onTriggerKeyDown}
            disabled={isRunDisabled}
            title={runLabel}
            aria-label={runLabel}
            aria-haspopup={isRunMenuAllowed ? 'menu' : undefined}
            aria-expanded={isRunMenuAllowed ? isRunMenuOpen : undefined}
          >
            {isRunSubmitting || isRunRedirecting ? <LoaderCircle size={14} className="spin" /> : <RunPlayIcon size={14} />}
          </button>
          {isRunMenuOpen && hasUnsavedChanges && (
            <RunOptionsMenu
              menuProps={runMenu.menuProps}
              isBusy={isLoading || isSaving || isSubmitting}
              onRestoreSavedDraft={() => runMenu.activateItem(onRestoreSavedDraft)}
              onRunCurrentDraft={() => runMenu.activateItem(onRunCurrentDraft)}
            />
          )}
        </div>
      ) : null}
    </div>
  );
}
