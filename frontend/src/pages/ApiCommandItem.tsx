import type { ReactNode } from 'react';
import { Copy, Download } from 'lucide-react';
import { InfoTip } from '../components/common/InfoTip';

interface CommandItemProps {
  index: number | string;
  title: ReactNode;
  command: string;
  isCopied: boolean;
  onCopy: () => void;
  copyLabel?: string;
  extraAction?: { label: string; onClick: () => void };
  hint?: string;
  titleTip?: string;
  isDisabled?: boolean;
  children?: ReactNode;
}

export function CommandItem({ index, title, command, isCopied, onCopy, copyLabel, extraAction, hint, titleTip, isDisabled, children }: CommandItemProps) {
  return (
    <article className="api-command-item">
      <header>
        <span>
          {typeof index === 'number' || index ? `${index}. ${title}` : title}
          {titleTip ? <InfoTip text={titleTip} /> : null}
        </span>
        <div className="api-yaml-preview-actions" style={extraAction ? undefined : { display: 'contents' }}>
          {extraAction ? (
            <button className="icon-btn" type="button" aria-label={extraAction.label} onClick={extraAction.onClick}>
              <Download size={14} />
            </button>
          ) : null}
          <button
            className={`icon-btn ${isCopied ? 'is-copied' : ''}`}
            type="button"
            aria-label={copyLabel ?? 'Copy command'}
            onClick={onCopy}
            disabled={isDisabled}
          >
            <Copy size={14} />
          </button>
        </div>
      </header>
      {hint ? <InfoTip text={hint} /> : null}
      {children}
      <pre><code>{command}</code></pre>
    </article>
  );
}
