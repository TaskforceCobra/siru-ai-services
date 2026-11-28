import React from 'react'

const LABEL = { router: 'Route', agent: 'Agent', tool_call: 'Tool call', tool_result: 'Result', memory: 'Memory', guard: 'Guard',
  llm: 'Model', checkpoint: 'Checkpoint', turn_end: 'Turn end', transcript: 'Speech', turn: 'Turn', reconnecting: 'Network', error: 'Error' }

function detail(e) {
  switch (e.ev) {
    case 'router': return `${e.route} · decided by ${e.by}${e.groups?.length ? ' · tools: ' + e.groups.join(', ') : ''}${e.rule_hits?.length ? ' · ' + e.rule_hits.join('; ') : ''}${e.flags?.red_flag ? ' · red flag: ' + e.flags.red_flag : ''}`
    case 'agent': return `${e.model}, effort ${e.effort} · groups ${e.tool_groups.join(', ')}`
    case 'tool_call': return `${e.tool} (${e.group}, ${e.plane} plane${e.requires_tap ? ', tap only' : ''}) ${JSON.stringify(e.args)}`
    case 'tool_result': return `${e.tool} ${e.ok ? 'ok' : 'error: ' + e.error} in ${e.ms} ms · ${(e.calls || []).join(' | ') || e.endpoint} · tables: ${(e.tables || []).join(', ') || 'none'}`
    case 'memory': return `${e.op}${e.count != null ? ', ' + e.count + ' item(s)' : ''}${e.tier ? ', ' + e.tier : ''}${e.ids?.length ? ', ids ' + e.ids.join(', ') : ''}${e.result ? ' ' + JSON.stringify(e.result) : ''}`
    case 'guard': return `${e.check} ${e.result} · ${e.detail}${e.matched ? ' ' + JSON.stringify(e.matched) : ''}`
    case 'llm': return `${e.purpose}${e.served_by ? ' · ' + e.served_by : ''}${e.fell_back ? ' (fallback)' : ''} · in ${e.input_tokens}, out ${e.output_tokens}, cache read ${e.cache_read_tokens} · ₹${e.cost_inr}${e.first_text_ms ? ' · first text ' + e.first_text_ms + ' ms' : ''}`
    case 'checkpoint': return e.resumed ? `Resumed from step ${e.step}` : `Step ${e.step ?? '-'} saved${e.saved ? ': ' + e.saved : ''}`
    case 'transcript': return e.tts ? `Spoken reply via ${e.provider}` : `“${e.text}” via ${e.provider}`
    case 'turn_end': return `${e.status} · first text ${e.first_text_ms ?? '-'} ms · total ${e.total_ms} ms · ${e.model_calls} model call(s) · tokens ${e.input_tokens}/${e.output_tokens} · ₹${e.cost_inr}`
    case 'reconnecting': return `Stream lost; retrying the same turn (attempt ${e.attempt})`
    case 'error': return e.message || e.code
    default: return null
  }
}

export default function Trace({ order, traces, latency, audit, onCloseAudit }) {
  return (
    <section className="panel">
      <div className="panel-head">
        <div className="panel-title">Turn trace</div>
        <div className="metrics">
          {latency && Object.entries(latency).map(([k, v]) => (
            <span key={k} className="metric">{k === 'photo' ? 'Photo turns' : 'Turns'} first text <b>p50 {v.first_text_ms_p50} ms</b> · <b>p95 {v.first_text_ms_p95} ms</b> ({v.turns})</span>
          ))}
        </div>
      </div>
      <div className="trace-body">
        {audit && (
          <div className="drawer">
            <div className="row" style={{ justifyContent: 'space-between' }}>
              <div className="panel-title">Memory and audit</div>
              <button className="btn sm ghost" onClick={onCloseAudit}>Close</button>
            </div>
            <div className="small muted">Consents: {Object.entries(audit.consents).map(([k, v]) => `${k} ${v.replace('_', ' ')}`).join(' · ')}</div>
            <table className="table"><thead><tr><th>#</th><th>Tier</th><th>Memory</th><th>Source</th></tr></thead><tbody>
              {audit.memories.length === 0 && <tr><td colSpan={4} className="muted">No memories kept.</td></tr>}
              {audit.memories.map((m) => <tr key={m.id}><td>{m.id}</td><td>{m.tier}</td><td>{m.text}</td><td className="muted">{m.source}</td></tr>)}
            </tbody></table>
            <table className="table"><thead><tr><th>Op</th><th>Actor</th><th>Memory</th><th>Reason</th><th>When (UTC)</th></tr></thead><tbody>
              {audit.audit.map((a) => <tr key={a.id}><td>{a.op}</td><td>{a.actor}</td><td>{a.memory_id ?? '-'}</td><td>{a.reason}</td>
                <td className="muted mono">{String(a.created_at).slice(0, 16).replace('T', ' ')}</td></tr>)}
            </tbody></table>
          </div>
        )}
        {order.length === 0 && !audit && <div className="empty">Each turn's route, tools, memory operations, guards, tokens and cost appear here.</div>}
        {order.map((tid) => {
          const evs = traces[tid] || []
          const end = evs.find((e) => e.ev === 'turn_end')
          const route = evs.find((e) => e.ev === 'router')
          return (
            <details key={tid} className="turn" open={tid === order[0]}>
              <summary>
                {route && <span className="route">{route.route}</span>}
                <span className="mono muted">{tid}</span>
                {end && <span className="turn-stats"><span>{end.first_text_ms ?? '-'} ms</span><span>{end.model_calls} model</span><span>₹{end.cost_inr}</span></span>}
              </summary>
              <div className="events">
                {evs.map((e, i) => {
                  const d = detail(e)
                  return d && (
                    <div key={i} className="ev">
                      <span className="t mono">{e.at_ms ?? ''}</span>
                      <span className={'k k-' + e.ev}>{LABEL[e.ev] || e.ev}</span>
                      <span className="d">{d}</span>
                    </div>
                  )
                })}
              </div>
            </details>
          )
        })}
      </div>
    </section>
  )
}
