import { Info } from 'lucide-react';
import './ApiDocsPanel.css';

interface DocStep {
  title: string;
  body: string;
  code?: string;
}

const DOC_STEPS: DocStep[] = [
  {
    title: 'Create project in V-Bio web',
    body: 'Create a project in the web app before submitting via API.'
  },
  {
    title: 'Create token and bind project',
    body: 'Each token belongs to one user. Choose a project and grant submit, cancel or delete access.',
    code: 'POST /vbio-api/tokens\n{ "project_id": "<id>", "allow_submit": true }'
  },
  {
    title: 'Use generated submit command',
    body: 'Choose a backend if available, then copy the curl command. The project sets the workflow.'
  },
  {
    title: 'YAML format (prediction)',
    body: 'Start with version and sequences. Use smiles or ccd for ligands. Constraints, properties and templates are optional.'
  },
  {
    title: 'Track and download',
    body: 'Check status, then download the ZIP with the same project_id and token.',
    code: 'GET /vbio-api/status/<task_id>\nGET /vbio-api/results/<task_id>'
  },
  {
    title: 'Cancel or delete safely',
    body: 'Cancel stops a run. Delete removes its record. Both require token permissions.',
    code: 'DELETE /vbio-api/tasks/<task_id>?project_id=<project_id>&operation_mode=cancel'
  },
  {
    title: 'Reuse from history',
    body: 'Reuse copied commands from history.'
  }
];

export function ApiDocsPanel() {
  return (
    <section className="panel api-docs-panel">
      <div className="api-section-head">
        <h2><Info size={16} /> API Docs</h2>
        <span className="muted small">Seven steps from project setup to result download.</span>
      </div>
      <div className="api-doc-steps">
        {DOC_STEPS.map((step, index) => (
          <details key={step.title} className="api-doc-step" open={index === 0}>
            <summary>
              <span className="api-doc-step-num">{index + 1}</span>
              <strong>{step.title}</strong>
            </summary>
            <div className="api-doc-step-body">
              <p>{step.body}</p>
              {step.code ? (
                <pre className="api-doc-step-code"><code>{step.code}</code></pre>
              ) : null}
            </div>
          </details>
        ))}
      </div>
    </section>
  );
}
