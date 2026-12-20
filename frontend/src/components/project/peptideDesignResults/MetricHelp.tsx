import { ChevronDown, CircleAlert } from 'lucide-react';
import { lazy, Suspense, useId, useLayoutEffect, useRef, useState } from 'react';
import type { PeptideDesignCandidate } from './parseHelpers';
import { createPortal } from 'react-dom';

const MetricFormula = lazy(() => import('./MetricFormula'));

export function MetricHelp({ oral = false, axis }: { oral?: boolean; axis?: PeptideDesignCandidate['paretoAxis'] }) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [section, setSection] = useState<'formula' | 'validation' | null>(null);
  const [open, setOpen] = useState(false);

  useLayoutEffect(() => {
    const button = trigger.current;
    const popup = panel.current;
    if (!open || !button || !popup) {
      setSection(null);
      return;
    }
    const position = () => {
      const anchor = button.getBoundingClientRect();
      const { width, height } = popup.getBoundingClientRect();
      const left = anchor.left + anchor.width / 2 - width / 2;
      const below = anchor.bottom + 8;
      const above = anchor.top - height - 8;
      const top = below + height + 12 <= innerHeight ? below : above >= 12 ? above : (innerHeight - height) / 2;
      popup.style.left = Math.max(12, Math.min(left, document.documentElement.clientWidth - width - 12)) + 'px';
      popup.style.top = Math.max(12, top) + 'px';
    };
    const dismiss = (event: Event) => {
      if (event.target instanceof Node && !button.contains(event.target) && !popup.contains(event.target)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      if (popup.contains(document.activeElement)) button.focus();
      setOpen(false);
    };
    position();
    const observer = new ResizeObserver(position);
    observer.observe(popup);
    window.addEventListener('resize', position);
    document.addEventListener('scroll', position, true);
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('focusin', dismiss);
    document.addEventListener('keydown', escape);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', position);
      document.removeEventListener('scroll', position, true);
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('focusin', dismiss);
      document.removeEventListener('keydown', escape);
    };
  }, [open]);

  return (
    <>
      <button
        type="button"
        className="polar-help-trigger"
        ref={trigger}
        aria-label={oral ? "Oral guide" : "Polar fraction guide"}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-haspopup="dialog"
        onKeyDown={(event) => {
          if (open && event.key === 'Tab' && !event.shiftKey) {
            event.preventDefault();
            panel.current?.querySelector('button')?.focus();
          }
        }}
        onFocus={(event) => {
          if (event.currentTarget.matches(':focus-visible')) setOpen(true);
        }}
        onClick={(event) => {
          event.stopPropagation();
          setOpen((visible) => !visible);
        }}
      >
        <CircleAlert size={15} strokeWidth={1.8} aria-hidden="true" />
      </button>
      {open && createPortal(
        <div ref={panel} id={id} className="polar-help-panel" role="dialog" aria-label={oral ? 'Oral ranking' : 'Polar fraction bands'}
          onKeyDown={(event) => {
            if (event.key !== 'Tab') return;
            const buttons = event.currentTarget.querySelectorAll('button');
            if (event.target === buttons[event.shiftKey ? 0 : buttons.length - 1]) {
              trigger.current?.focus();
              if (event.shiftKey) event.preventDefault();
              else setOpen(false);
            }
          }}
          onClick={(event) => event.stopPropagation()}>
          {oral ? (
            <>
              <strong>Oral · relative rank</strong>
              <p>Low, Medium and High mark the bottom, middle and top thirds of the current results. Ties share a rank.</p>
              <p>The score reflects backbone hydrogen bonds and size. It does not predict oral bioavailability.</p>
              <small>Unranked means all scores are tied. Front compares binding and Oral
                {axis === 'polar_floor' ? ' with polar fraction capped at 0.214. This limit does not predict solubility.'
                  : axis === 'solubility_um_ph74' ? ' with measured solubility from shared assays at pH 7.4.' : '.'}</small>
            </>
          ) : (
            <>
              <strong>Polar fraction</strong>
              <p>Approximate thirds of 6,829 cyclic peptides in CycPeptMPDB, 6–12 residues long.</p>
              <div className="polar-help-comparison">
                <b>Low</b><span>Below 0.214</span>
                <b>Medium</b><span>0.214–0.247</span>
                <b>High</b><span>Above 0.247</span>
              </div>
              <p>High means a larger share of polar atoms. It does not imply better absorption.</p>
              <small>Exploratory bands. No validated cutoff for bicyclic peptides or custom residues.</small>
            </>
          )}
          {(['formula', 'validation'] as const).map((key) => (
            <div key={key}>
              <button
                type="button"
                className="polar-validation-toggle"
                aria-expanded={section === key}
                aria-controls={id + key}
                onClick={() => setSection(section === key ? null : key)}
              >
                {key === 'formula' ? 'Formula' : oral ? 'Oral validation' : 'Solubility validation'}
                <ChevronDown size={15} aria-hidden="true" />
              </button>
              <section id={id + key} hidden={section !== key}>
                {section === key && (key === 'formula' ? (
                  <Suspense fallback={<p>Loading formula…</p>}>
                    <MetricFormula oral={oral} />
                  </Suspense>
                ) : <Validation oral={oral} />)}
              </section>
            </div>
          ))}
        </div>,
        document.body
      )}
    </>
  );
}

function Validation({ oral }: { oral: boolean }) {
  if (oral) {
    return (
      <>
        <p>ROC AUC for the continuous score on isolated RDKit conformers. Production structures were not tested.</p>
        <table className="polar-validation-table">
          <thead><tr><th>Endpoint</th><th>Count</th><th>AUC</th></tr></thead>
          <tbody>
            <tr><th scope="row">Rat oral F ≥ 10%</th><td>20</td><td>0.345</td></tr>
            <tr><th scope="row">PAMPA</th><td>3,104</td><td>0.487</td></tr>
            <tr><th scope="row">Caco-2</th><td>137</td><td>0.373</td></tr>
          </tbody>
        </table>
        <p>PAMPA and Caco-2 measure permeability (log₁₀ P ≥ −6). None of these checks showed reliable enrichment.</p>
      </>
    );
  }

  return (
    <>
      <p>ROC AUC for detecting solubility below 30 µM. Lower fractions were tested as a signal of low solubility.</p>
      <table className="polar-validation-table">
        <thead><tr><th>ChEMBL 37</th><th>Raw value</th><th>Bands</th></tr></thead>
        <tbody>
          <tr><th scope="row">Initial · 97</th><td>0.866</td><td>0.793</td></tr>
          <tr><th scope="row">Additional · 27</th><td>0.730</td><td>0.618</td></tr>
        </tbody>
      </table>
      <p>Low solubility affected 29 of 97 and 8 of 27. Conditions varied. Capping at 0.214 reduced AUC to 0.612 and 0.516.</p>
      <p>In a separate linear peptide check, all 2,628 sequence–solvent pairs fell in High (band AUC 0.500).</p>
    </>
  );
}
