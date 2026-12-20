import { useEffect, useRef } from 'react';
import { Field } from '../../components/common/Field';
import { LazyJSMEEditor as JSMEEditor } from '../../components/project/LazyJSMEEditor';
import { MemoLigand2DPreview } from '../../components/project/Ligand2DPreview';
import type { CustomResidueBackbone } from '../../types/models';
import { firstBackboneSlotError, generateCustomResidueCode } from '../../utils/constraintAtomOptions';
import { toggleTerminalAmide } from '../../utils/rdkitClient';
import { CUSTOM_RESIDUE_SCAFFOLD_SMILES } from './peptideCustomResidues';

export const CUSTOM_BACKBONE_SLOTS = ['n', 'ca', 'c', 'o', 'oxt'] as const;
export type CustomBackboneSlot = (typeof CUSTOM_BACKBONE_SLOTS)[number];

const CUSTOM_BACKBONE_SLOT_LABELS: Record<CustomBackboneSlot, string> = { n: 'N', ca: 'CA', c: 'C', o: 'O', oxt: 'OXT' };

export const customBackboneSlotLabel = (slot: CustomBackboneSlot): string => CUSTOM_BACKBONE_SLOT_LABELS[slot];

interface Props {
  isOpen: boolean;
  fixedPosition?: number | null;
  userId: string;
  editingCcd: string;
  disabled: boolean;
  draftSmiles: string;
  draftName: string;
  draftBaseResidue: string;
  draftBackbone: Partial<CustomResidueBackbone>;
  isDraftAmidated: boolean;
  isDraftValid: boolean;
  autoStatus: 'idle' | 'failed';
  slotErrors: Record<string, string>;
  armedSlot: CustomBackboneSlot | null;
  assignedIndices: number[];
  backboneAtomLabels: string[] | null;
  onAtomClick: (atomIndex: number) => void;
  onResetBackbone: () => void;
  highlightColors: Record<number, [number, number, number]> | null;
  onSmilesChange: (v: string) => void;
  onNameChange: (v: string) => void;
  onBaseResidueChange: (v: string) => void;
  onAmidatedChange: (v: boolean) => void;
  onArmSlot: (v: CustomBackboneSlot | null | ((prev: CustomBackboneSlot | null) => CustomBackboneSlot | null)) => void;
  saveError?: string;
  onSave: () => void;
  onClose: () => void;
}

export function CustomResidueEditorModal(p: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    element.showModal();
    return () => element.close();
  }, [p.isOpen, p.fixedPosition]);
  if (!p.isOpen) return null;
  const editor = (
    <div className="peptide-custom-editor">
      <div className="peptide-custom-editor-head">
        <strong>
          {p.editingCcd ? 'Edit custom residue' : 'Add custom residue'}
          {p.fixedPosition && ` · Position ${p.fixedPosition}`}
        </strong>
        <button type="button" className="btn btn-ghost btn-compact" onClick={p.onClose}>
          Close
        </button>
      </div>
      <div className="peptide-custom-editor-grid">
        <Field label="CCD">
          <input
            value={p.editingCcd || generateCustomResidueCode(p.userId, p.draftSmiles.trim())}
            readOnly
            title="Generated from your user ID and the structure."
          />
        </Field>
        <Field label="Name">
          <input
            value={p.draftName}
            disabled={p.disabled}
            onChange={(event) => p.onNameChange(event.target.value)}
            placeholder="Custom residue"
          />
        </Field>
        <Field label="Base residue">
          <select
            value={p.draftBaseResidue}
            disabled={p.disabled}
            onChange={(event) => p.onBaseResidueChange(event.target.value)}
          >
            {'ARNDCQEGHILKMFPSTWYV'.split('').map((aa) => (
              <option key={aa} value={aa}>
                {aa}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <div className="peptide-custom-editor-main">
        <div className="jsme-editor-container component-jsme-shell peptide-custom-jsme">
          <JSMEEditor smiles={p.draftSmiles} height={360} onSmilesChange={p.onSmilesChange} />
        </div>
        <div className="peptide-custom-preview">
          <MemoLigand2DPreview
            smiles={p.draftSmiles}
            width={240}
            height={160}
            highlightAtomIndices={p.assignedIndices.length ? p.assignedIndices : undefined}
            highlightAtomColorsOverride={p.highlightColors}
            atomLabels={p.backboneAtomLabels}
            onAtomClick={p.armedSlot ? p.onAtomClick : undefined}
          />
          <div className="peptide-custom-backbone-slots" role="group" aria-label="Backbone atom slots">
            {CUSTOM_BACKBONE_SLOTS.map((slot) => {
              const idx = p.draftBackbone[slot];
              const armed = p.armedSlot === slot;
              const label = customBackboneSlotLabel(slot);
              return (
                <button
                  key={slot}
                  type="button"
                  className={`peptide-custom-backbone-slot${armed ? ' armed' : ''}${idx === undefined ? ' empty' : ''}${p.slotErrors[slot] ? ' error' : ''}`}
                  onClick={() => p.onArmSlot((prev) => (prev === slot ? null : slot))}
                  aria-pressed={armed}
                  title={armed
                    ? `Click an atom in the preview to set ${label}`
                    : `Set ${label}${idx === undefined ? '' : ` (atom #${idx + 1})`}`}
                >
                  <span className="peptide-custom-backbone-slot-label">{label}</span>
                  <span className="peptide-custom-backbone-slot-value">{idx === undefined ? '—' : `#${idx + 1}`}</span>
                </button>
              );
            })}
          </div>
          {firstBackboneSlotError(p.slotErrors) ? (
            <span className="peptide-custom-invalid">{firstBackboneSlotError(p.slotErrors)}</span>
          ) : null}
          <div className="peptide-custom-backbone-foot">
            <button
              type="button"
              className="peptide-custom-backbone-reset"
              onClick={() => void p.onResetBackbone()}
              title="Re-run auto backbone detection"
            >
              Auto
            </button>
            {p.saveError && <div role="alert">{p.saveError}</div>}
            {!p.isDraftValid ? (
              <span className="peptide-custom-invalid">Draw an amino-acid backbone (N–CA–C=O).</span>
            ) : null}
            {p.autoStatus === 'failed' ? (
              <span className="peptide-custom-invalid">
                Couldn't detect the full backbone. Click atoms to assign N, CA, C, O and OXT. For a
                C-terminal amide, turn on amidation first.
              </span>
            ) : null}
          </div>
        </div>
      </div>
      <label className="field peptide-custom-smiles">
        <span>Custom residue SMILES</span>
        <input
          value={p.draftSmiles}
          disabled={p.disabled}
          onChange={(event) => p.onSmilesChange(event.target.value)}
        />
      </label>
      <label className="switch-field peptide-custom-amidation">
        <input
          type="checkbox"
          checked={p.isDraftAmidated}
          disabled={p.disabled}
          onChange={async (event) => {
            const nextAmidated = event.target.checked;
            const currentSmiles = String(p.draftSmiles || '').trim() || CUSTOM_RESIDUE_SCAFFOLD_SMILES;
            const transformed = await toggleTerminalAmide(currentSmiles, p.draftBackbone, nextAmidated);
            if (!transformed || transformed === currentSmiles) return;
            p.onAmidatedChange(nextAmidated);
            p.onSmilesChange(transformed);
          }}
        />
        <span>C-terminal amidation</span>
      </label>
      <div className="peptide-custom-editor-actions">
        <button
          type="button"
          className="btn btn-primary btn-compact"
          disabled={p.disabled || Boolean(p.saveError) || !p.draftSmiles.trim() || !p.isDraftValid || Boolean(firstBackboneSlotError(p.slotErrors))}
          onClick={p.onSave}
        >
          Save residue
        </button>
      </div>
    </div>
  );
  if (!p.fixedPosition) return editor;
  return (
    <dialog
      ref={dialog}
      className="peptide-fixed-editor"
      aria-label={`Custom residue at position ${p.fixedPosition}`}
      onCancel={p.onClose}
    >
      {editor}
    </dialog>
  );
}
