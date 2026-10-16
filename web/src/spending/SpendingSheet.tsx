import { useEffect, useState } from "react";
import { type SpendCall, type SpendTotal, type SpendingReport, type SpendingTotals, getSpending } from "../api";
import { costLabel, promptTokens, tokens, totalLabel, usd } from "./format";

const dateFormat = new Intl.DateTimeFormat(undefined, { month: "long", day: "numeric", year: "numeric" });
const timeFormat = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });

/** Everything spent, live: this page, today, this character, all time, and by kind. */
export function SpendingSheet({ spending, personaName }: { spending: SpendingTotals | null; personaName: string }) {
  const [report, setReport] = useState<SpendingReport | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    const refresh = () => getSpending().then((next) => { if (alive) { setReport(next); setFailed(false); } }).catch(() => { if (alive) setFailed(true); });
    void refresh();
    // Background work can spend while the sheet is open, so keep it current.
    const timer = setInterval(refresh, 10_000);
    return () => { alive = false; clearInterval(timer); };
  }, [spending]);

  const totals = report?.totals ?? spending;
  const demo = !!totals?.demo;
  if (!totals) return <p className="panel-intro">Loading spending…</p>;
  const conversation = totals.conversation;
  const saved = totals.all_time.uncached_usd - totals.all_time.usd;

  return <div className="spending">
    {failed && <p className="spend-footnote message-error" role="alert">Couldn't refresh spending. Showing the last known totals.</p>}
    {demo && <p className="panel-intro">You're on demo replies, so nothing is billed. Token counts are rough estimates.</p>}

    <section className="spend-hero" aria-label="This conversation">
      <span className="eyebrow">THIS CONVERSATION</span>
      <span className="spend-hero-value">{totalLabel(conversation, demo)}</span>
      <span className="spend-hero-meta">{conversation.calls ? `${conversation.calls} ${conversation.calls === 1 ? "model call" : "model calls"} · ${tokens(promptTokens(conversation))} prompt · ${tokens(conversation.output_tokens)} reply tokens` : "Nothing spent yet on this page."}</span>
    </section>

    <div className="spend-tiles">
      <Tile label="Today" total={totals.today} demo={demo} />
      <Tile label={`With ${personaName}`} total={totals.character} demo={demo} />
      <Tile label="All time" total={totals.all_time} demo={demo} />
    </div>

    {report && report.conversation_calls.length > 0 && <ReplyStrip calls={report.conversation_calls} />}

    {conversation.calls > 0 && <section className="preference-section spend-section">
      <h3>Where this page's tokens went</h3>
      <dl className="spend-dl">
        <div><dt>Remembered context (cache reads)</dt><dd>{tokens(conversation.cache_read_tokens)}</dd></div>
        <div><dt>Newly cached</dt><dd>{tokens(conversation.cache_write_tokens)}</dd></div>
        <div><dt>New prompt</dt><dd>{tokens(conversation.input_tokens)}</dd></div>
        <div><dt>Replies, including thinking</dt><dd>{tokens(conversation.output_tokens)}</dd></div>
      </dl>
    </section>}

    {report && <section className="preference-section spend-section">
      <h3>By character</h3>
      <Breakdown rows={report.by_character} demo={demo} empty="No replies yet." />
    </section>}

    {report && <section className="preference-section spend-section">
      <h3>By kind of work</h3>
      <Breakdown rows={report.by_kind} demo={demo} empty="No model calls yet." />
      {!report.by_kind.some((row) => row.key !== "reply") && <p className="spend-footnote">Background work, like memory consolidation, will be listed here once it exists. Every model call the app makes is recorded.</p>}
    </section>}

    {!demo && saved > 0.000001 && <p className="spend-saved">Prompt caching has saved about {usd(saved)} so far.</p>}

    <p className="spend-footnote">
      Each message re-sends the conversation so far, so replies usually cost a little more as a page grows. The first reply also pays once to cache the character's notes, which later replies read back cheaply. Costs are estimated at Anthropic list prices{report ? <> as of {dateFormat.format(new Date(`${report.prices.as_of}T12:00:00`))} (<a href={report.prices.source} target="_blank" rel="noreferrer">pricing</a>)</> : null}; your actual bill can differ. Totals keep counting after transcripts fade, but never store message text.
    </p>
  </div>;
}

function Tile({ label, total, demo }: { label: string; total: SpendTotal; demo: boolean }) {
  return <div className="spend-tile"><span className="spend-tile-label">{label}</span><span className="spend-tile-value">{totalLabel(total, demo)}</span><span className="spend-tile-meta">{total.calls} {total.calls === 1 ? "call" : "calls"}</span></div>;
}

function Breakdown({ rows, demo, empty }: { rows: SpendTotal[]; demo: boolean; empty: string }) {
  if (!rows.length) return <p className="spend-footnote">{empty}</p>;
  return <table className="spend-table">
    <thead><tr><th scope="col">Name</th><th scope="col">Calls</th><th scope="col">Cost</th></tr></thead>
    <tbody>{rows.map((row) => <tr key={row.key ?? "none"}><th scope="row">{row.label ?? row.key}</th><td>{row.calls}</td><td>{totalLabel(row, demo)}</td></tr>)}</tbody>
  </table>;
}

/** One bar per reply on this page, so growth and outliers are visible at a glance. */
function ReplyStrip({ calls }: { calls: SpendCall[] }) {
  const [active, setActive] = useState<number | null>(null);
  const values = calls.map((call) => call.usd ?? 0);
  const max = Math.max(...values, 0);
  const shown = active ?? calls.length - 1;
  const call = calls[shown];
  return <section className="preference-section spend-section" aria-label="Cost of each reply on this page">
    <h3>Reply by reply</h3>
    <p className="spend-strip-readout" aria-live="polite">
      Reply {shown + 1} · {timeFormat.format(new Date(call.created_at))} · <strong>{costLabel(call)}</strong> · {tokens(promptTokens(call))} prompt / {call.output_tokens == null ? "?" : tokens(call.output_tokens)} reply tokens
    </p>
    <div className="spend-strip" onMouseLeave={() => setActive(null)}>
      {calls.map((item, index) => {
        const height = max > 0 ? Math.max(6, ((item.usd ?? 0) / max) * 100) : 6;
        return <button type="button" key={index} className={`spend-bar ${item.status === "partial" ? "is-partial" : ""} ${index === shown ? "is-active" : ""}`} style={{ height: `${height}%` }}
          aria-label={`Reply ${index + 1}: ${costLabel(item)}`} onMouseEnter={() => setActive(index)} onFocus={() => setActive(index)} onBlur={() => setActive(null)} />;
      })}
    </div>
    {calls.some((item) => item.status === "partial") && <p className="spend-footnote"><span className="spend-key is-partial" aria-hidden="true" /> Striped bars were stopped early; they show the least the reply cost.</p>}
  </section>;
}
