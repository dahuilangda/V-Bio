import { ChevronDown, CircleAlert } from 'lucide-react';
import { useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

export function MetricHelp({ oral = false }: { oral?: boolean }) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [open, setOpen] = useState(false);

  useLayoutEffect(() => {
    const button = trigger.current;
    const popup = panel.current;
    if (!open || !button || !popup) {
      setExpanded(false);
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
    window.addEventListener('resize', position);
    document.addEventListener('scroll', position, true);
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('focusin', dismiss);
    document.addEventListener('keydown', escape);
    return () => {
      window.removeEventListener('resize', position);
      document.removeEventListener('scroll', position, true);
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('focusin', dismiss);
      document.removeEventListener('keydown', escape);
    };
  }, [open, expanded]);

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
          if (open && !oral && event.key === 'Tab' && !event.shiftKey) {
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
            if (event.key === 'Tab') {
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
              <small>Unranked means there are no distinct scores to compare. Front marks a binding and oral trade-off.</small>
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
              <button
                type="button"
                className="polar-validation-toggle"
                aria-expanded={expanded}
                aria-controls={id + '-validation'}
                onClick={() => setExpanded((visible) => !visible)}
              >
                Solubility validation <ChevronDown size={15} aria-hidden="true" />
              </button>
              <section id={id + '-validation'} hidden={!expanded}>
                <p>ROC AUC for detecting solubility below 30 µM. Lower polar fraction indicates higher risk.</p>
                <table className="polar-validation-table">
                  <thead><tr><th>ChEMBL 37</th><th>Raw value</th><th>Bands</th></tr></thead>
                  <tbody>
                    <tr><th scope="row">Initial · 97</th><td>0.866</td><td>0.793</td></tr>
                    <tr><th scope="row">New · 27</th><td>0.730</td><td>0.618</td></tr>
                  </tbody>
                </table>
                <p>29 of 97 initial and 8 of 27 new structures had low solubility. Assay conditions varied.</p>
              </section>
              <small>Exploratory bands. No validated cutoff for bicyclic peptides or custom residues.</small>
            </>
          )}
        </div>,
        document.body
      )}
    </>
  );
}
