import { ChevronDown, CircleAlert } from 'lucide-react';
import { lazy, Suspense, useId, useLayoutEffect, useRef, useState } from 'react';
import type { PeptideDesignCandidate } from './parseHelpers';
import { createPortal } from 'react-dom';
import './MetricHelp.css';

const MetricFormula = lazy(() => import('./MetricFormula'));

export function MetricHelp({ oral = false, axis, version, design = false }: { design?: boolean; oral?: boolean; version?: number; axis?: PeptideDesignCandidate['paretoAxis'] }) {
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
        aria-label={oral ? "Permeability guide" : "Solubility guide"}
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
        <div ref={panel} id={id} className="polar-help-panel" role="dialog" aria-label={oral ? 'Permeability ranking' : 'Solubility bands'}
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
              <strong>Permeability · relative rank</strong>
              <p>Low, Medium and High mark the bottom, middle and top thirds of the current results. Ties share a rank.</p>
              <p>{version === 2
                ? 'Experimental ranking by lipophilicity, ring count and polarity. High does not imply absorption.'
                : version === 1
                ? 'Experimental ranking by composition. It performed poorly on independent scaffolds.'
                : 'Legacy score based on backbone hydrogen bonds and length. It does not estimate absorption.'}</p>
              {design ? <small>Rank binding and permeability together, including modifications and the linker. Bicyclic peptides lack validation.</small> :
              <small>Unranked means all scores are tied. Front compares binding and permeability
                {axis === 'polar_floor' ? ' with polar fraction capped at 0.214. This limit does not predict solubility.'
                  : axis === 'carbon_polar_ratio' ? ' with a lower carbon-to-polar ratio favored for solubility.'
                  : axis === 'solubility_um_ph74' ? ' with measured solubility from shared assays at pH 7.4.' : '.'}</small>}
            </>
          ) : (
            <>
              <strong>Solubility</strong>
              {design && <p>Prefer higher median solubility in shared assays at pH 7.4. If any candidate lacks comparable data, favor lower ratios for the entire pool.</p>}
              {axis === 'carbon_polar_ratio' && <p>Front favors lower ratios for the entire pool. Individual measurements remain visible.</p>}
              {axis === 'solubility_um_ph74' && <p>Front favors higher median µM across shared assays at pH 7.4. Repeats are grouped by study and assay first.</p>}
              <p>Values in µM are measured. High, Medium and Low are exploratory estimates based on the adjusted carbon-to-polar ratio.</p>
              <div className="polar-help-comparison">
                <b>High</b><span>Below 3.00</span>
                <b>Medium</b><span>3.00–3.25</span>
                <b>Low</b><span>Above 3.25</span>
              </div>
              <p>Lower ratios indicate more polar groups per carbon. These bands cannot determine a concentration or account for pH.</p>
              <small>Unvalidated for bicyclic peptides and custom residues.</small>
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
                {key === 'formula' ? 'Formula' : oral ? 'Permeability validation' : 'Solubility validation'}
                <ChevronDown size={15} aria-hidden="true" />
              </button>
              <section id={id + key} hidden={section !== key}>
                {section === key && (key === 'formula' ? (
                  <Suspense fallback={<p>Loading formula…</p>}>
                    <MetricFormula oral={oral} version={version} />
                  </Suspense>
                ) : <Validation oral={oral} version={version} />)}
              </section>
            </div>
          ))}
        </div>,
        document.body
      )}
    </>
  );
}

function Validation({ oral, version }: { oral: boolean; version?: number }) {
  if (oral && version === 2) {
    return (
      <>
        <p>Development · CycPeptMPDB 1.2, 6–12 residues, uncensored records grouped by structure. Positive at ≥ 10⁻⁶ cm/s.</p>
        <table className="polar-validation-table">
          <thead><tr><th>Assay</th><th>Count</th><th>AUC</th><th>EF25</th></tr></thead>
          <tbody>
            <tr><th scope="row">PAMPA</th><td>6,393</td><td>0.740</td><td>1.33</td></tr>
            <tr><th scope="row">Caco-2</th><td>1,065</td><td>0.752</td><td>1.49</td></tr>
          </tbody>
        </table>
        <p>AUC uses continuous scores. EF25 compares the top quarter’s hit rate with the full set.</p>
        <p>Within one 38-compound Caco-2 series, AUC was 0.206. ChEMBL informed the formula. Stereoisomers can tie and rankings can reverse within a series. Independent validation is pending.</p>
      </>
    );
  }
  if (oral && version === 1) {
    return (
      <>
        <p>Development · CycPeptMPDB 1.2, P ≥ 10⁻⁶ cm/s.</p>
        <table className="polar-validation-table">
          <thead><tr><th>Assay</th><th>Count</th><th>AUC</th><th>EF25</th></tr></thead>
          <tbody>
            <tr><th scope="row">PAMPA</th><td>3,104</td><td>0.724</td><td>1.30</td></tr>
            <tr><th scope="row">Caco-2</th><td>137</td><td>0.749</td><td>1.34</td></tr>
            <tr><th scope="row">RRCK</th><td>142</td><td>0.571</td><td>1.00</td></tr>
          </tbody>
        </table>
        <p>EF25 compares the top quarter’s hit rate with the full set.</p>
        <p>Independent ChEMBL scaffolds · AUC 0.150 for Caco-2 (28) and 0.375 for PAMPA (10). No reliable separation. Bicyclic peptides remain unvalidated.</p>
      </>
    );
  }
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
      <p>Development ROC AUC for solubility below 30 µM. Raw uses C′/P. Bands rank Low as highest risk.</p>
      <table className="polar-validation-table">
        <thead><tr><th>ChEMBL 37</th><th>Raw value</th><th>Bands</th></tr></thead>
        <tbody>
          <tr><th scope="row">Initial · 97</th><td>0.866</td><td>0.814</td></tr>
          <tr><th scope="row">Additional · 27</th><td>0.730</td><td>0.615</td></tr>
        </tbody>
      </table>
      <p>Low solubility affected 29 of 97 and 8 of 27. Conditions varied. These exploratory cutoffs reflect both datasets.</p>
      <p>In a separate linear peptide check, all 2,628 sequence–solvent pairs fell in High (band AUC 0.500).</p>
    </>
  );
}
