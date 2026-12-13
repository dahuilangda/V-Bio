import { memo, useCallback, useMemo, useState } from 'react';
import { ChevronRight, ListTree, LoaderCircle } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { parseCopilotQuestions } from '../../api/copilotApi';
import type { CopilotPlannerQuestion, CopilotTraceStep, ProjectCopilotMessage } from '../../types/models';
import { formatDateTime } from '../../utils/date';
import { formatTraceStep, readPlan, readPlannerTrace, readActionResolutions, type CopilotPlanProgress } from './copilotTraceUi';
import './CopilotMessageCards.css';

export function PlanProgressList({ plan }: { plan: CopilotPlanProgress }) {
  return (
    <ol className="copilot-plan-progress" aria-label="Plan progress">
      {plan.steps.map((step, index) => {
        const isDone = index < plan.current;
        const isCurrent = index === plan.current;
        return (
          <li
            key={`${index}-${step.slice(0, 32)}`}
            className={`copilot-plan-step${isDone ? ' is-done' : ''}${isCurrent ? ' is-current' : ''}`}
            aria-current={isCurrent ? 'step' : undefined}
          >
            <span className="copilot-plan-step-mark" aria-hidden="true">{isDone ? '✓' : isCurrent ? '▶' : '○'}</span>
            <span className="copilot-plan-step-text">{step}</span>
          </li>
        );
      })}
    </ol>
  );
}

function author(message: ProjectCopilotMessage): string {
  if (message.role === 'assistant') return 'V-Bio Copilot';
  return message.user_name || message.username || 'User';
}


const TraceStepRow = memo(function TraceStepRow({ step, isLast }: { step: CopilotTraceStep; isLast: boolean }) {
  return (
    <li className={`copilot-trace-item${isLast ? ' is-current' : ''}`}>
      {formatTraceStep(step)}
    </li>
  );
});

function TraceStepList({ steps, isLastHighlighted }: { steps: CopilotTraceStep[]; isLastHighlighted?: boolean }) {
  const lastIndex = steps.length - 1;
  return (
    <ol className="copilot-trace-list">
      {steps.map((step, index) => (
        <TraceStepRow
          key={`${step.round}-${step.event}-${index}`}
          step={step}
          isLast={Boolean(isLastHighlighted) && index === lastIndex}
        />
      ))}
    </ol>
  );
}

export const CopilotThinkingCard = memo(function CopilotThinkingCard({ steps, isLive, isPending, onExpand }: { steps: CopilotTraceStep[]; isLive?: boolean; isPending?: boolean; onExpand?: () => void }) {
  const [open, setOpen] = useState(Boolean(isLive));
  if (isLive && steps.length === 0) {
    return (
      <span className="copilot-thinking-inline">
        <LoaderCircle className="copilot-thinking-spark spin" size={13} aria-hidden="true" />
        <span className="copilot-thinking-title">Working…</span>
      </span>
    );
  }
  const ThinkingIcon = isLive ? LoaderCircle : ListTree;
  return (
    <div className={`copilot-thinking-card${isLive ? ' is-live' : ''}${open ? ' is-open' : ''}`}>
      <button
        type="button"
        className="copilot-thinking-head"
        onClick={() => {
          const next = !open;
          setOpen(next);
          if (next && isPending && onExpand) onExpand();
        }}
        aria-expanded={open}
      >
        <ThinkingIcon className={`copilot-thinking-spark${isLive ? ' spin' : ''}`} size={13} aria-hidden="true" />
        <span className="copilot-thinking-title">{isLive ? 'Working' : 'Steps'}</span>
        <span className="copilot-thinking-meta">
          {isPending ? '' : `${steps.length} ${steps.length === 1 ? 'step' : 'steps'}`}
        </span>
        <ChevronRight className="copilot-thinking-chev" size={12} aria-hidden="true" />
      </button>
      <div className="copilot-thinking-body">
        <div className="copilot-thinking-body-inner">
          {open ? <TraceStepList steps={steps} isLastHighlighted={isLive} /> : null}
        </div>
      </div>
    </div>
  );
});

function readPlannerQuestions(value: unknown): CopilotPlannerQuestion[] {
  return parseCopilotQuestions(value);
}

interface ObservationRecord {
  source: string;
  fields: { key: string; value: string }[];
}

function readObservationRecords(value: unknown): ObservationRecord[] {
  if (!Array.isArray(value)) return [];
  const records: ObservationRecord[] = [];
  const META_KEYS = new Set(['source', 'query', 'count', 'ok', 'error', 'metadata', 'index']);
  for (const item of value) {
    if (!item || typeof item !== 'object') continue;
    const obs = item as Record<string, unknown>;
    const candidates: Record<string, unknown>[] = Array.isArray(obs.results)
      ? obs.results.filter((r): r is Record<string, unknown> => !!r && typeof r === 'object')
      : [obs];
    for (const rec of candidates.slice(0, 3)) {
      const fields: { key: string; value: string }[] = [];
      for (const [key, val] of Object.entries(rec)) {
        if (!key || META_KEYS.has(key) || key.startsWith('_') || key.endsWith('Url') || key.endsWith('url')) continue;
        if (val === null || val === undefined || typeof val === 'object') continue;
        const text = String(val).trim();
        if (!text) continue;
        fields.push({ key, value: text });
      }
      if (fields.length > 0) {
        records.push({ source: String(obs.source || ''), fields });
      }
    }
  }
  return records;
}

function CopilotObservationCard({ records }: { records: ObservationRecord[] }) {
  const hasLongField = records.some((rec) => rec.fields.some((f) => f.value.length > 60));
  const [expanded, setExpanded] = useState(hasLongField);
  return (
    <div className="copilot-observation-card">
      <button
        type="button"
        className="copilot-observation-toggle"
        onClick={() => setExpanded((prev) => !prev)}
      >
        {expanded ? '▾' : '▸'} Retrieved data ({records.length})
      </button>
      {expanded ? (
        <div className="copilot-observation-records">
          {records.map((rec, i) => (
            <dl className="copilot-observation-record" key={`obs-${i}`}>
              {rec.fields.map((f) => (
                <div className="copilot-observation-field" key={f.key}>
                  <dt>{f.key}</dt>
                  <dd className={f.value.length > 80 ? 'is-long' : ''}>{f.value}</dd>
                </div>
              ))}
            </dl>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function CopilotQuestionCard({
  questions,
  isDisabled,
  onAnswer
}: {
  questions: CopilotPlannerQuestion[];
  isDisabled: boolean;
  onAnswer: (answer: string) => void;
}) {
  const isSingle = questions.length === 1;
  const [answers, setAnswers] = useState<Record<number, string>>({});
  const [otherOpen, setOtherOpen] = useState<Record<number, boolean>>({});
  const [otherText, setOtherText] = useState<Record<number, string>>({});
  const recordAnswer = (index: number, text: string) => {
    if (isSingle) {
      onAnswer(text);
      return;
    }
    setAnswers((prev) => ({ ...prev, [index]: text }));
  };
  const submitOther = (index: number, questionText: string) => {
    const text = String(otherText[index] || '').trim();
    if (!text) return;
    setOtherOpen((prev) => ({ ...prev, [index]: false }));
    setOtherText((prev) => ({ ...prev, [index]: '' }));
    recordAnswer(index, `${questionText} ${text}`);
  };
  const allAnswered = isSingle || questions.every((_, i) => answers[i]);
  const submit = () => {
    const lines = questions.map((_, i) => answers[i]).filter(Boolean);
    if (lines.length === 0) return;
    onAnswer(lines.join('\n'));
  };
  const remaining = questions.length - Object.keys(answers).filter((index) => answers[Number(index)]).length;
  return (
    <div className="copilot-question-stack" aria-label="Copilot questions">
      {questions.map((question, questionIndex) => {
        const answeredValue = answers[questionIndex];
        const isAnswered = Boolean(answeredValue);
        const showOther = question.kind === 'choice' && question.allowOther !== false;
        return (
          <div className={`copilot-question${isAnswered ? ' is-answered' : ''}`} key={`q-${questionIndex}`}>
            <p className="copilot-question-text">{question.text}</p>
            {question.kind === 'choice' && Array.isArray(question.options) && question.options.length > 0 ? (
              <div className="copilot-question-options">
                {question.options.map((option, optionIndex) => {
                  const selected = answeredValue === `${question.text} ${option.value}`;
                  return (
                    <button
                      type="button"
                      className={`copilot-question-chip${selected ? ' is-selected' : ''}`}
                      key={`q-${questionIndex}-o-${optionIndex}`}
                      disabled={isDisabled}
                      onClick={() => recordAnswer(questionIndex, `${question.text} ${option.value}`)}
                      title={option.hint || option.label}
                    >
                      {option.label}
                    </button>
                  );
                })}
                {showOther ? (
                  <button
                    type="button"
                    className={`copilot-question-chip copilot-question-other-chip${otherOpen[questionIndex] ? ' is-open' : ''}`}
                    key={`q-${questionIndex}-other`}
                    disabled={isDisabled}
                    onClick={() => setOtherOpen((prev) => ({ ...prev, [questionIndex]: !prev[questionIndex] }))}
                  >
                    Other…
                  </button>
                ) : null}
              </div>
            ) : null}
            {showOther && otherOpen[questionIndex] ? (
              <div className="copilot-question-other">
                <input
                  className="copilot-question-other-input"
                  type="text"
                  value={otherText[questionIndex] || ''}
                  disabled={isDisabled}
                  placeholder="Type your answer…"
                  onChange={(e) => setOtherText((prev) => ({ ...prev, [questionIndex]: e.target.value }))}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault();
                      submitOther(questionIndex, question.text);
                    }
                  }}
                />
                <button
                  type="button"
                  className="copilot-question-other-submit"
                  disabled={isDisabled || !String(otherText[questionIndex] || '').trim()}
                  onClick={() => submitOther(questionIndex, question.text)}
                >
                  Send
                </button>
              </div>
            ) : null}
            {question.kind === 'confirm' ? (
              <div className="copilot-question-options">
                {[
                  { label: 'Yes', value: 'yes' },
                  { label: 'No', value: 'no' },
                ].map((opt) => {
                  const selected = answeredValue === `${question.text} ${opt.value}`;
                  return (
                    <button
                      type="button"
                      className={`copilot-question-chip${selected ? ' is-selected' : ''}`}
                      key={`q-${questionIndex}-${opt.value}`}
                      disabled={isDisabled}
                      onClick={() => recordAnswer(questionIndex, `${question.text} ${opt.value}`)}
                    >
                      {opt.label}
                    </button>
                  );
                })}
              </div>
            ) : null}
            {question.kind === 'freeform' ? (
              <p className="copilot-question-hint">Type your answer below.</p>
            ) : null}
            {isAnswered ? <small className="copilot-question-answered">✓ Selected</small> : null}
          </div>
        );
      })}
      {!isSingle ? (
        <button
          type="button"
          className="copilot-question-submit"
          disabled={isDisabled || !allAnswered}
          onClick={submit}
        >
          {allAnswered ? 'Send answers' : `Answer ${remaining} more question${remaining === 1 ? '' : 's'}`}
        </button>
      ) : null}
    </div>
  );
}

const CopilotMarkdown = memo(function CopilotMarkdown({ content }: { content: string }) {
  return (
    <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml>
      {content}
    </ReactMarkdown>
  );
});

const EMPTY_TRACE: CopilotTraceStep[] = [];
export const CopilotMessageItem = memo(function CopilotMessageItem({
  message,
  isDisabled,
  isQuestionLocked,
  onAnswerQuestion,
  onLoadTrace
}: {
  message: ProjectCopilotMessage;
  isDisabled: boolean;
  isQuestionLocked: boolean;
  onAnswerQuestion: (answer: string) => void;
  onLoadTrace: (messageId: string) => void;
}) {
  const metadata = message.metadata;
  const trace = useMemo(
    () => (message.role === 'assistant' ? readPlannerTrace(metadata?.planner_trace) : []),
    [message.role, metadata]
  );
  const tracePending = message.role === 'assistant' && Boolean(metadata) && !('planner_trace' in (metadata || {}));
  const handleExpandTrace = useCallback(() => {
    onLoadTrace(message.id);
  }, [message.id, onLoadTrace]);
  const questions = useMemo(
    () => (message.role === 'assistant' ? readPlannerQuestions(metadata?.planner_questions) : []),
    [message.role, metadata]
  );
  const plannerState = String(metadata?.planner_state || '').trim();
  const showQuestions = plannerState === 'needs_input' && questions.length > 0;
  const plan = readPlan(metadata?.planner_plan);
  const observations = useMemo(
    () => (message.role === 'assistant' ? readObservationRecords(metadata?.planner_observations) : []),
    [message.role, metadata]
  );
  const showObservations = observations.length > 0;
  const hasFailedAction = message.role === 'system' && readActionResolutions(message).some((r) => r.status === 'failed');
  return (
    <article className={`copilot-message is-${message.role}${hasFailedAction ? ' is-action-failed' : ''}`}>
      <div className="copilot-message-meta">
        <strong>{author(message)}</strong>
        <span>{formatDateTime(message.created_at)}</span>
      </div>
      <div className="copilot-message-body">
        <CopilotMarkdown content={message.content} />
      </div>
      {plan ? <PlanProgressList plan={plan} /> : null}
      {showObservations ? <CopilotObservationCard records={observations} /> : null}
      {showQuestions ? (
        <CopilotQuestionCard questions={questions} isDisabled={isDisabled || isQuestionLocked} onAnswer={onAnswerQuestion} />
      ) : null}
      {trace.length > 0 ? (
        <CopilotThinkingCard steps={trace} />
      ) : tracePending ? (
        <CopilotThinkingCard steps={EMPTY_TRACE} isPending onExpand={handleExpandTrace} />
      ) : null}
    </article>
  );
});
