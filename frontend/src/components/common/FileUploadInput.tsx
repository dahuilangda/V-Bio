import { useRef } from 'react';
import { Upload, X } from 'lucide-react';

export interface FileUploadInputProps {
  accept?: string;
  fileName?: string | null;
  fileMeta?: string | null;
  placeholder?: string;
  buttonLabel?: string;
  disabled?: boolean;
  onSelectFile: (file: File | null) => void;
  onClear?: () => void;
  ariaLabel?: string;
}

export function FileUploadInput({
  accept,
  fileName,
  fileMeta,
  placeholder = 'No file chosen',
  buttonLabel = 'Choose File',
  disabled = false,
  onSelectFile,
  onClear,
  ariaLabel
}: FileUploadInputProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const displayName = String(fileName || '').trim();
  const displayMeta = String(fileMeta || '').trim();

  const openPicker = (event: React.MouseEvent) => {
    event.preventDefault();
    event.stopPropagation();
    if (!disabled) {
      inputRef.current?.click();
    }
  };

  return (
    <div className={`file-upload-control${disabled ? ' is-disabled' : ''}${displayName ? ' has-file' : ''}`}>
      <input
        ref={inputRef}
        type="file"
        className="file-upload-native"
        accept={accept}
        disabled={disabled}
        tabIndex={-1}
        aria-label={ariaLabel || buttonLabel}
        onChange={(event) => {
          const input = event.currentTarget;
          const file = input.files?.[0] || null;
          onSelectFile(file);
          input.value = '';
        }}
      />
      <button
        type="button"
        className="file-upload-trigger"
        disabled={disabled}
        onClick={openPicker}
      >
        <Upload size={13} aria-hidden="true" />
        <span>{buttonLabel}</span>
      </button>
      <div className="file-upload-display" title={displayName || placeholder} onClick={openPicker}>
        <span className={`file-upload-filename${displayName ? '' : ' is-placeholder'}`}>
          {displayName || placeholder}
        </span>
        {displayName && displayMeta ? <span className="file-upload-badge">{displayMeta}</span> : null}
      </div>
      {displayName && onClear ? (
        <button
          type="button"
          className="file-upload-clear"
          disabled={disabled}
          onClick={(event) => {
            event.preventDefault();
            event.stopPropagation();
            onClear();
          }}
          title="Remove file"
          aria-label="Remove file"
        >
          <X size={13} aria-hidden="true" />
        </button>
      ) : null}
    </div>
  );
}
