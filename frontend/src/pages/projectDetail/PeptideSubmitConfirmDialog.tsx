import { useEffect, useState } from 'react';
import { InfoTip } from '../../components/common/InfoTip';
import { useModalDialog } from '../../components/ui/useModalDialog';
import { backendLabel } from '../../config/engineCapabilities';
import { isValidNotifyEmail } from '../../utils/projectInputs';

export interface PeptideSubmitSummary {
  backend: string;
  proposerBackend?: string;
  designMode: string;
  chirality: string;
  oralDelivery?: boolean;
  solubility?: boolean;
  binderLengthLabel: string;
  iterations: number;
  populationSize: number;
  eliteSize: number;
  hasPocket: boolean;
}

interface PeptideSubmitConfirmDialogProps {
  isOpen: boolean;
  isSubmitting: boolean;
  defaultNotifyEmail: string;
  onCancel: () => void;
  onConfirm: (notifyEmail: string) => void;
  summary: PeptideSubmitSummary;
}

export function PeptideSubmitConfirmDialog({
  isOpen,
  isSubmitting,
  defaultNotifyEmail,
  onCancel,
  onConfirm,
  summary
}: PeptideSubmitConfirmDialogProps) {
  const [notifyEmail, setNotifyEmail] = useState(defaultNotifyEmail);
  const estimatedTasks = summary.iterations * summary.populationSize;
  const dialog = useModalDialog(isOpen, isSubmitting ? () => {} : onCancel);

  useEffect(() => {
    if (!isOpen) return;
    setNotifyEmail(defaultNotifyEmail);
  }, [isOpen, defaultNotifyEmail]);

  if (!isOpen) return null;

  const designMode = summary.designMode.charAt(0).toUpperCase() + summary.designMode.slice(1);
  const hasInvalidEmail = notifyEmail.trim().length > 0 && !isValidNotifyEmail(notifyEmail);
  const rows: Array<[string, string]> = [
    ['Design strategy', backendLabel(summary.proposerBackend || 'esm3')],
    ['Predict & score', backendLabel(summary.backend)],
    ['Design mode', designMode],
    ['Chirality', summary.chirality === 'd' ? 'D-peptide' : 'L-peptide'],
    ['Pareto objectives', summary.oralDelivery || summary.solubility
      ? ['Binding', summary.oralDelivery && 'Permeability', summary.solubility && 'Solubility'].filter(Boolean).join(' · ')
      : 'Default'],
    ['Binder length', summary.binderLengthLabel],
    ['Generations × population', `${summary.iterations} × ${summary.populationSize} (elite ${summary.eliteSize})`],
    ['Pocket guidance', summary.hasPocket ? 'Enabled' : 'None']
  ];

  return (
    <div className="modal-mask" role="dialog" aria-modal="true" aria-label="Review and submit" onClick={isSubmitting ? undefined : onCancel}>
      <div
        className="modal modal-sm"
        onClick={(event) => event.stopPropagation()}
        {...dialog}
      >
        <h2>Review &amp; submit</h2>
        <table className="peptide-submit-confirm-table">
          <tbody>
            {rows.map(([key, value]) => (
              <tr key={key}>
                <td className="muted">{key}</td>
                <td>{value}</td>
              </tr>
            ))}
            <tr>
              <td className="muted">Estimated tasks</td>
              <td>{estimatedTasks} candidate predictions</td>
            </tr>
            <tr>
              <td className="muted">Estimated time</td>
              <td>~2–15 min per candidate; total time depends on queue load</td>
            </tr>
          </tbody>
        </table>
        {hasInvalidEmail ? (
          <p className="muted small" style={{ color: 'var(--danger)' }}>
            Enter a valid email, or leave it empty for no notification.
          </p>
        ) : null}
        <label className="field peptide-submit-confirm-email">
          <span>
            Email me when finished (optional)
            <InfoTip text="Sends one email when the run completes." align="start" />
          </span>
          <input
            type="email"
            value={notifyEmail}
            onChange={(event) => setNotifyEmail(event.target.value)}
            placeholder="you@example.com"
            disabled={isSubmitting}
          />
        </label>
        <div className="peptide-submit-confirm-actions">
          <button type="button" className="btn btn-ghost" onClick={onCancel} disabled={isSubmitting}>
            Back
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => onConfirm(notifyEmail.trim())}
            disabled={isSubmitting || hasInvalidEmail}
          >
            {isSubmitting ? 'Submitting…' : 'Submit'}
          </button>
        </div>
      </div>
    </div>
  );
}
