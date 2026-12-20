import katex from 'katex';
import 'katex/dist/katex.min.css';

function Equation({ tex }: { tex: string }) {
  const html = katex.renderToString(tex, { displayMode: true, trust: false, throwOnError: true, strict: 'error' });
  return <div className="peptide-equation" dangerouslySetInnerHTML={{ __html: html }} />;
}

export default function MetricFormula({ oral, version }: { oral: boolean; version?: number }) {
  if (!oral) {
    return (
      <>
        <Equation tex="R = \frac{C'}{P}" />
        <Equation tex="P = n_{\mathrm N} + n_{\mathrm O} - n_{\mathrm{N,0}}" />
        <p>Count all nitrogen and oxygen atoms, then subtract peptide amide nitrogens with no attached hydrogen.</p>
        <Equation tex="C' = n_{\mathrm C} - n_{\mathrm{C=O,pep}}" />
        <p>Count carbon atoms except peptide carbonyl carbons. A higher ratio means more carbon per polar atom.</p>
      </>
    );
  }

  if (version === 2) {
    return (
      <>
        <Equation tex="W = \min(L-K/2,\,5-L)" />
        <p>L is RDKit Crippen cLogP. K counts all rings, including the macrocycle. The preferred cLogP shifts with ring count.</p>
        <Equation tex="S = 0.5 + \frac{W-P/4}{H}" />
        <p>H counts heavy atoms. P counts nitrogen and oxygen atoms except peptide amide nitrogens without hydrogen. The score is clipped to [0, 1].</p>
        <Equation tex="r = \frac{n_{<} + n_{=}/2}{n}" />
        <p>Count lower scores plus half the ties, divided by the number scored. Low below ⅓, High above ⅔, Medium otherwise. All tied is Unranked.</p>
      </>
    );
  }

  if (version === 1) {
    return (
      <>
        <Equation tex="S = \frac{C_*}{C_*+P+A}" />
        <Equation tex="C_* = \min\!\left(C',\frac{0.786}{0.214}P\right)" />
        <p>P counts N and O except peptide amide N without H. C′ counts carbons except peptide carbonyls.</p>
        <p>A counts aromatic rings. Each adds one empirical penalty. Extra carbon earns no credit below a polar fraction of 0.214.</p>
        <Equation tex="r = \frac{n_{<} + n_{=}/2}{n}" />
        <p>Count lower scores plus half the ties, divided by the number scored. Low below ⅓, High above ⅔, Medium otherwise. All tied is Unranked.</p>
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
