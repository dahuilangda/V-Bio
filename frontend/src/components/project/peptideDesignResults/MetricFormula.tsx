import katex from 'katex';
import 'katex/dist/katex.min.css';

function Equation({ tex }: { tex: string }) {
  const html = katex.renderToString(tex, { displayMode: true, trust: false, throwOnError: true, strict: 'error' });
  return <div className="peptide-equation" dangerouslySetInnerHTML={{ __html: html }} />;
}

export default function MetricFormula({ oral }: { oral: boolean }) {
  if (!oral) {
    return (
      <>
        <Equation tex="f_{\mathrm{polar}} = \frac{P}{P+C'}" />
        <Equation tex="P = n_{\mathrm N} + n_{\mathrm O} - n_{\mathrm{N,0}}" />
        <p>Count all nitrogen and oxygen atoms, then subtract peptide amide nitrogens with no attached hydrogen.</p>
        <Equation tex="C' = n_{\mathrm C} - n_{\mathrm{C=O,pep}}" />
        <p>Count carbon atoms except peptide carbonyl carbons. This fraction measures composition. Surface exposure can vary with conformation.</p>
      </>
    );
  }

  return (
    <>
      <Equation tex="S = 0.55q + 0.25b + 0.20\ell" />
      <Equation tex="q = \frac{D-U}{D},\quad b = \min\!\left(1,\frac{B}{B_{\min}}\right)" />
      <p>Of D backbone NH donors, U are unpaired. If D is zero, q is 1. B counts internal backbone hydrogen bonds.</p>
      <Equation tex="\ell = \frac{12-L}{6}" />
      <p>For lengths L of 6–7, 8–9 or 10–12 residues, the bond target is 1, 2 or 3, respectively.</p>
      <Equation tex="r = \frac{n_{<} + n_{=}/2}{n}" />
      <p>Among n scored candidates, count lower scores and half of ties, including this candidate. The middle third includes both boundaries.</p>
    </>
  );
}
