import { useEffect, useState } from 'react';
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion';
import { Bot, Compass, Send, Sparkles, X } from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import { assistantChat } from '../api/client';
import { useWorkspace } from '../context/WorkspaceContext';
import { InvestigatorBrief } from './InvestigatorBrief';
import { SarvamTools } from './SarvamTools';

const steps = [
  ['/dashboard', 'Dashboard', 'See the overview of your workspace.'],
  ['/investigations', 'Investigations', 'Create and select a case workspace.'],
  ['/evidence', 'Evidence Vault', 'Upload and inspect evidence for the selected case.'],
  ['/intelligence', 'TraceMind Core', 'Explore correlations and relationships.'],
  ['/chronotrace', 'ChronoTrace', 'Review events in chronological order.'],
  ['/verification', 'Verification Centre', 'Review findings and record decisions.'],
  ['/narrative', 'Narrative & Readiness', 'Review the case narrative and readiness.'],
  ['/reports', 'Reports', 'Export a structured investigation report.'],
];
type Turn = { role: 'user' | 'assistant'; content: string };
const tourRequest = /\b(tour|walkthrough|walk me through|show (me )?(the )?(website|around)|guide me around)\b/i;

export function SarvamAssistant() {
  const { activeInvestigationId } = useWorkspace();
  const navigate = useNavigate();
  const location = useLocation();
  const reduced = useReducedMotion();
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState<number | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [input, setInput] = useState('');
  const [includeCase, setIncludeCase] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [briefOpen, setBriefOpen] = useState(false);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [toolText, setToolText] = useState('');

  useEffect(() => {
    setTurns([]);
    setIncludeCase(false);
    setError('');
    setBriefOpen(false);
    setToolsOpen(false);
    setToolText('');
  }, [activeInvestigationId]);

  useEffect(() => {
    if (step === null) return;
    const header = document.querySelector('[data-tour-heading]');
    header?.classList.add('sarvam-tour-highlight');
    return () => header?.classList.remove('sarvam-tour-highlight');
  }, [step, location.pathname]);

  useEffect(() => {
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { setOpen(false); setStep(null); }
    };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, []);

  function goTo(index: number) {
    setOpen(false);
    setStep(index);
    navigate(steps[index][0]);
  }

  async function send(text: string) {
    const question = text.trim();
    if (!question || busy) return;
    setInput('');
    setError('');
    if (tourRequest.test(question)) { goTo(0); return; }
    const next: Turn[] = [...turns, { role: 'user', content: question }];
    setTurns(next);
    setBusy(true);
    try {
      // Use the same authenticated request path as the rest of the workspace.
      const reply = await assistantChat(next.slice(-5).map(t => ({ ...t, content: t.content.slice(0, 2000) })),
        includeCase ? activeInvestigationId : undefined);
      setTurns([...next, { role: 'assistant', content: reply }]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not reach Sarvam. Try again.');
      setTurns(turns);
      setInput(question);
    } finally { setBusy(false); }
  }

  return <>
    <button className="sarvam-launch" type="button" aria-label="Open TraceMind assistant"
      aria-expanded={open} onClick={() => { setOpen(v => !v); setStep(null); }}>{open ? <X size={23}/> : <Bot size={25} />}</button>
    <AnimatePresence>
      {open && <motion.section className="sarvam-panel" aria-label="TraceMind assistant"
        initial={{ opacity: 0, y: reduced ? 0 : 12 }} animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: reduced ? 0 : 8 }} transition={{ duration: reduced ? 0 : 0.18 }}>
        <div className="sarvam-head"><span className="sarvam-avatar"><Sparkles size={20}/></span>
          <div className="sarvam-title"><strong>TraceMind Assistant</strong><small>AI workspace companion</small></div>
          <button onClick={() => setOpen(false)} aria-label="Close assistant"><X size={18}/></button></div>
        {toolsOpen ? <SarvamTools key={activeInvestigationId} caseId={activeInvestigationId} initialText={toolText}
          onChat={text => { setInput(text); setToolsOpen(false); }} /> :
        briefOpen ? <InvestigatorBrief key={activeInvestigationId} id={activeInvestigationId}
          onClose={() => { setBriefOpen(false); setOpen(false); }} /> : <>
        <div className="sarvam-messages" aria-live="polite">
          {!turns.length && <div className="sarvam-welcome"><Sparkles size={18}/><strong>How can I help?</strong><p>Summarize a case, explore analysis logic, or take a guided tour.</p></div>}
          {turns.map((t, i) => <div key={i} className={`sarvam-turn ${t.role}`}>{t.content}</div>)}
          {busy && <p>Thinking…</p>}
          {error && <p role="alert">{error}</p>}
        </div>
        <div className="sarvam-actions">
          <button onClick={() => void send('Summarize the selected case.')}
            disabled={busy || !activeInvestigationId || !includeCase}>Case summary</button>
          <button onClick={() => void send('Explain how evidence correlation works.')} disabled={busy}>Explain logic</button>
          <button onClick={() => goTo(0)}><Compass size={14}/> Website tour</button>
          <button disabled={!activeInvestigationId} onClick={() => setBriefOpen(true)}>Investigator brief</button>
          <button onClick={() => { setToolText(''); setToolsOpen(true); }}>Sarvam tools</button>
          <button disabled={busy || !activeInvestigationId || !includeCase}
            onClick={() => void send('Draft a concise investigation report from the supplied case findings. Separate observed facts, inferences, gaps and review needs.')}>Draft report</button>
          {turns.at(-1)?.role === 'assistant' && <button onClick={() => {
            setToolText(turns.at(-1)?.content || ''); setToolsOpen(true);
          }}>Read or translate reply</button>}
        </div>
        {activeInvestigationId && <label className="sarvam-consent"><input type="checkbox" checked={includeCase}
          onChange={e => setIncludeCase(e.target.checked)} /> Send case summary and findings to Sarvam</label>}
        <form className="sarvam-form" onSubmit={e => { e.preventDefault(); void send(input); }}>
          <input value={input} maxLength={2000} onChange={e => setInput(e.target.value)}
            placeholder="Ask a question…" aria-label="Ask the assistant" />
          <button disabled={busy || !input.trim()} aria-label="Send message"><Send size={18}/></button>
        </form></>}
        {(briefOpen || toolsOpen) && <button onClick={() => { setBriefOpen(false); setToolsOpen(false); }}>Back to chat</button>}
      </motion.section>}
      {step !== null && <motion.section className="sarvam-tour" aria-label="Website tour"
        initial={{ opacity: 0, y: reduced ? 0 : 8 }} animate={{ opacity: 1, y: 0 }}>
        <div className="sarvam-head"><strong>Tour · {step + 1}/{steps.length}</strong>
          <button onClick={() => setStep(null)} aria-label="End tour"><X size={18}/></button></div>
        <strong>{steps[step][1]}</strong><p>{steps[step][2]}</p>
        <div className="sarvam-actions">
          <button disabled={step === 0} onClick={() => goTo(step - 1)}>Back</button>
          <button onClick={() => step === steps.length - 1 ? setStep(null) : goTo(step + 1)}>
            {step === steps.length - 1 ? 'Finish' : 'Next'}</button>
          <button onClick={() => goTo(0)}>Restart</button>
        </div>
      </motion.section>}
    </AnimatePresence>
  </>;
}
