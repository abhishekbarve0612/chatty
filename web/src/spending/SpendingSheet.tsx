import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { EMPTY_SPEND_TOTAL, getUsageCalls, usageUrl, type PersonaSummary, type SpendingTotals, type UsageCall, type UsageFilters } from "../api";
import { Avatar } from "../ui/Avatar";
import { Button } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { CostReceipt } from "./CostReceipt";
import { costLabel, latestTotal, promptTokens, tokens, totalLabel, usd } from "./format";
import type { SpendScope, useUsage } from "./useUsage";

const empty = EMPTY_SPEND_TOTAL;
const callCount = (count: number) => `${tokens(count)} ${count === 1 ? "call" : "calls"}`;
type Page = { key: string; items: UsageCall[]; next: number | null };

export function SpendingSheet({ spending, personaName, personaId, personas, sessionId, initialScope = "conversation", usage }: {
  spending: SpendingTotals | null;
  personaName: string;
  personaId: string;
  personas: PersonaSummary[];
  sessionId: string | null;
  initialScope?: SpendScope;
  usage: ReturnType<typeof useUsage>;
}) {
  const [scope, setScope] = useState<SpendScope>(initialScope);
  const [character, setCharacter] = useState(personaId);
  const [work, setWork] = useState("all");
  const [model, setModel] = useState("");
  const [page, setPage] = useState<Page | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const [loadedOlder, setLoadedOlder] = useState(false);
  const version = useRef(0);
  const request = useRef<AbortController | null>(null);
  const attemptedCursor = useRef<number | null | undefined>(undefined);
  const preservingOlder = useRef(false);
  const mounted = useRef(true);
  const report = usage.summary;
  const demo = report?.demo ?? spending?.demo ?? false;
  const characters = [
    ...personas.map((entry) => ({ ...entry, earlier: false })),
    ...(report?.by_character.flatMap((row) => row.key && !personas.some((entry) => entry.id === row.key)
      ? [{ id: row.key, name: row.label ?? row.key, tagline: "Earlier character", earlier: true }] : []) ?? []),
  ];
  const name = characters.find((entry) => entry.id === character)?.name ?? personaName;
  const reportedCharacter = report?.by_character.find((row) => row.key === character) ?? (report ? empty : undefined);
  const characterTotal = character === personaId ? latestTotal(spending?.character, reportedCharacter) : reportedCharacter;
  const selected = scope === "conversation" ? spending?.conversation : scope === "app" ? latestTotal(spending?.all_time, report?.overall) : characterTotal;
  const title = scope === "conversation" ? "This conversation" : scope === "app" ? "The whole app" : `Time with ${name}`;
  const scopeEmpty = scope === "conversation" && !sessionId;
  const filters = useMemo<UsageFilters>(() => ({
    ...(scope === "conversation" && sessionId ? { session_id: sessionId } : {}),
    ...(scope === "character" ? { persona_id: character } : {}),
    ...(work !== "all" ? { background: work === "background" } : {}),
    ...(model ? { model } : {}),
  }), [scope, sessionId, character, work, model]);
  const queryKey = JSON.stringify([scopeEmpty, filters]);
  const visible = page?.key === queryKey ? page.items : [];

  const load = useCallback(async (before?: number | null) => {
    const current = ++version.current;
    attemptedCursor.current = before;
    if (before != null) { preservingOlder.current = true; setLoadedOlder(true); }
    request.current?.abort();
    if (scopeEmpty) { setPage({ key: queryKey, items: [], next: null }); setLoading(false); setFailed(false); return; }
    const controller = new AbortController(); request.current = controller;
    setLoading(true); setFailed(false);
    try {
      const next = await getUsageCalls(filters, before, controller.signal);
      if (mounted.current && current === version.current) {
        setPage((previous) => ({ key: queryKey, items: before && previous?.key === queryKey ? [...previous.items, ...next.items.filter((item) => !previous.items.some((old) => old.id === item.id))] : next.items, next: next.next_before_id }));
        if (before) setLoadedOlder(true);
      }
    } catch {
      if (mounted.current && current === version.current && !controller.signal.aborted) setFailed(true);
    } finally { if (mounted.current && current === version.current) setLoading(false); }
  }, [filters, queryKey, scopeEmpty]);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; version.current++; request.current?.abort(); };
  }, []);
  useEffect(() => { preservingOlder.current = false; setLoadedOlder(false); setNewActivity(false); void load(); }, [load]);
  const priorRevision = useRef(usage.revision);
  const [newActivity, setNewActivity] = useState(false);
  useEffect(() => {
    if (usage.revision === priorRevision.current) return;
    priorRevision.current = usage.revision;
    if (preservingOlder.current || loadedOlder) setNewActivity(true);
    else void load();
  }, [usage.revision, loadedOlder, load]);

  return <div className="spending spending-notebook">
    <div className="spend-sheet-intro"><span className={`spend-live ${usage.connection === "live" && !usage.failed ? "is-live" : ""}`}><span aria-hidden="true" />{usage.failed ? "Totals need a refresh" : usage.connection === "live" ? "Updates as you talk" : usage.connection === "reconnecting" ? "Live updates paused" : usage.connection === "unavailable" ? "Updates on refresh" : "Connecting to usage"}</span><span>Estimated USD</span></div>
    {(usage.failed || usage.connection === "reconnecting") && <div className="spend-refresh-notice"><p>Showing the last known totals. Live updates will resume when connected.</p><Button type="button" onClick={() => void usage.refresh()} busy={usage.loading}>Refresh totals</Button></div>}
    <div className="spend-scope" role="group" aria-label="Spending scope">
      {([{ value: "conversation", label: "This conversation" }, { value: "character", label: `With ${name}` }, { value: "app", label: "All time" }] as const).map((entry) => <button type="button" key={entry.value} aria-pressed={scope === entry.value} onClick={() => { setScope(entry.value); setNewActivity(false); }} className={scope === entry.value ? "is-selected" : ""}>{entry.label}</button>)}
    </div>
    <section className="spend-ledger-hero" aria-label={title}>
      <span className="eyebrow">{title}</span><strong className="spend-hero-value">{totalLabel(selected, demo)}</strong>
      <p>{scope === "conversation" ? "Since this conversation began" : scope === "character" ? "Across every conversation with this character" : "Every recorded reply and background task"}<span> · {selected ? `${tokens(selected.calls)} ${selected.calls === 1 ? "call" : "calls"}` : "Loading totals"}</span></p>
      {selected?.incomplete ? <p className="spend-incomplete">{selected.incomplete} {selected.incomplete === 1 ? "call has" : "calls have"} incomplete pricing. The known amount is a lower bound.</p> : null}
    </section>
    {demo && <p className="spend-demo-note"><Icon name="leaf" size={17} />Demo replies aren't billed. Any earlier paid usage remains in these totals.</p>}

    {scope === "character" && <label className="spend-character-select">Character<select value={character} onChange={(event) => setCharacter(event.target.value)}>{characters.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}{entry.earlier ? " (earlier)" : ""}</option>)}</select></label>}
    {scope === "app" && <>
      <section className="spend-work-split" aria-label="Where spending goes">
        <div><span><i className="spend-key" />Direct replies</span><strong>{totalLabel(report?.foreground, demo)}</strong><small>{report ? callCount(report.foreground.calls) : "Loading…"}</small></div>
        <div><span><i className="spend-key background-key" />Background work</span><strong>{totalLabel(report?.background, demo)}</strong><small>{report ? callCount(report.background.calls) : "Loading…"}</small></div>
        {report && report.overall.usd > 0 && <div className="spend-proportion" aria-label="Share of known spending"><span style={{ width: `${Math.max(0, Math.min(100, report.foreground.usd / report.overall.usd * 100))}%` }} /></div>}
      </section>
      <section className="spend-characters" aria-label="Spending by character"><h3>Across characters</h3>{characters.map((entry) => {
        const amount = report?.by_character.find((row) => row.key === entry.id) ?? (report ? empty : undefined);
        return <button type="button" key={entry.id} aria-label={`Spending with ${entry.name}`} onClick={() => { setCharacter(entry.id); setScope("character"); }}><Avatar id={entry.id} name={entry.name} size="small" /><span>{entry.name}<small>{entry.earlier ? "Earlier character · " : ""}{amount ? callCount(amount.calls) : "Loading…"}</small></span><strong>{totalLabel(amount, demo)}</strong><Icon name="chevron" size={14} /></button>;
      })}</section>
    </>}

    <section className="spend-call-section" aria-label="Recorded calls">
      <div className="spend-section-heading"><h3>Call receipts</h3>{!scopeEmpty && <a className="spend-export" href={usageUrl(filters, true)} download>Export CSV</a>}</div>
      <p className="spend-ledger-caption">Replies and background tasks · {report?.timezone ?? "local time"}. Filters affect receipts, not totals.</p>
      <div className="spend-filters"><label>Work type<select aria-label="Work type" value={work} onChange={(event) => setWork(event.target.value)}><option value="all">All work</option><option value="foreground">Direct replies</option><option value="background">Background work</option></select></label><label>Model<select aria-label="Model" value={model} onChange={(event) => setModel(event.target.value)}><option value="">All models</option>{report?.by_model.filter((row) => row.key).map((row) => <option value={row.key!} key={row.key}>{row.key}</option>)}</select></label></div>
      {newActivity && <Button type="button" variant="outline" className="spend-new-activity" onClick={() => { setNewActivity(false); preservingOlder.current = false; setLoadedOlder(false); void load(); }}>New activity · Refresh calls</Button>}
      {failed && <div className="spend-refresh-notice" role="alert"><p>Couldn't load calls. Your totals and the last loaded receipts are still here.</p><Button type="button" onClick={() => void load(attemptedCursor.current)}>Try again</Button></div>}
      <div className="spend-call-list" aria-busy={loading}>
        {visible.map((call) => <CallRow key={call.id} call={call} timezone={report?.timezone} />)}
        {!visible.length && !loading && !failed && <div className="spend-empty"><Icon name="aside" size={25} /><p>{scopeEmpty ? "Your next reply will start this conversation's receipt." : "No calls match this view yet."}</p><span>{scopeEmpty ? "The app and character totals keep their history." : "Try another scope or change the filters."}</span></div>}
        {loading && <p className="spend-loading" role="status">{visible.length ? "Loading older calls…" : "Opening the ledger…"}</p>}
      </div>
      {page?.key === queryKey && page.next != null && !failed && <Button type="button" variant="outline" className="spend-load-older" busy={loading} onClick={() => void load(page.next)}>Load older calls</Button>}
    </section>
    {selected && selected.calls > 0 && <details className="spend-token-details"><summary>Tokens & caching <Icon name="chevron" size={15} /></summary><dl><div><dt>Prompt tokens</dt><dd>{tokens(promptTokens(selected))}</dd></div><div><dt>Read from cache</dt><dd>{tokens(selected.cache_read_tokens)}</dd></div><div><dt>Written to cache</dt><dd>{tokens(selected.cache_write_tokens)}</dd></div><div><dt>Output, including thinking</dt><dd>{tokens(selected.output_tokens)}</dd></div></dl>{!selected.incomplete && selected.uncached_usd > selected.usd && <p>Caching saved approximately {usd(selected.uncached_usd - selected.usd)}.</p>}</details>}
    <footer className="spend-method-note"><p>Estimates use model list prices{report ? ` dated ${report.prices.as_of}` : ""}. They may differ from your bill. Totals include recorded usage; a reply's cost arrives when it finishes.</p><p>The ledger keeps usage metadata after conversations fade. It contains no message text.{report && <> <a href={report.prices.source} target="_blank" rel="noreferrer">Pricing source</a></>}</p></footer>
  </div>;
}

function CallRow({ call, timezone }: { call: UsageCall; timezone?: string }) {
  const date = new Date(call.created_at);
  const time = Number.isNaN(date.getTime()) ? "Time unavailable" : new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZone: timezone }).format(date);
  const outcomes = { completed: "Completed", stopped: "Stopped", error: "Failed", declined: "Declined", unrecorded: "Outcome unavailable" };
  return <details className={`spend-call ${call.background ? "is-background" : ""}`}>
    <summary aria-label={`${call.kind_label}: ${costLabel(call)}. Show call receipt`}><span className="spend-call-mark" aria-hidden="true"><Icon name={call.background ? "leaf" : "aside"} size={17} /></span><span className="spend-call-main"><strong>{call.kind_label}</strong><span>{call.persona_name ? `${call.persona_name} · ` : ""}<time dateTime={call.created_at}>{time}</time></span><span className={`spend-outcome outcome-${call.outcome}`}>{outcomes[call.outcome]}{call.duration_ms != null ? ` · ${(call.duration_ms / 1000).toFixed(1)}s` : ""}</span></span><strong className="spend-call-amount">{costLabel(call)}</strong><Icon name="chevron" size={14} /></summary>
    <div className="spend-call-detail"><CostReceipt cost={call} background={call.background} /><p className="spend-call-reference">Call #{call.id}{call.effort ? ` · ${call.effort} effort` : ""}{call.error_code ? ` · ${call.error_code.replaceAll("_", " ")}` : ""}</p></div>
  </details>;
}
