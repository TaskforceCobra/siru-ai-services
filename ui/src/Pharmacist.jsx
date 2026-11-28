import React, { useEffect, useState } from 'react'
import { DAYS, pharmacistDecide, pharmacistReply, pharmacistRequest, pharmacistRequests, rupees } from './api.js'
import { Alert } from './Icons.jsx'

const KIND = { order_review: 'Order review', rx_review: 'Prescription review', chat: 'Chat' }

// Pharmacist workspace on the platform side: approve prescription orders, verify AI-drafted prescriptions, reply.
export default function Pharmacist() {
  const [day, setDay] = useState('day1')
  const [list, setList] = useState([])
  const [sel, setSel] = useState(null)
  const [note, setNote] = useState('')
  const today = DAYS[day]

  async function load() { setList((await pharmacistRequests(today)).requests || []) }
  useEffect(() => { load(); const i = setInterval(load, 3000); return () => clearInterval(i) }, [day])

  async function open(id) { setSel(await pharmacistRequest(id, today)); setNote('') }
  async function decide(decision) {
    await pharmacistDecide(sel.id, decision, note || (decision === 'approve' ? 'Checked and approved.' : 'Not approved.'), today)
    setSel(null); load()
  }
  async function reply() { if (note.trim()) { await pharmacistReply(sel.id, note, today); open(sel.id) } }

  return (
    <div>
      <header className="appbar">
        <div className="logo"><div className="logo-mark">S</div><div className="logo-text">SIRU <span>Pharmacist</span></div></div>
        <div className="seg">
          <button className={day === 'day1' ? 'on' : ''} onClick={() => setDay('day1')}>Day 1 · 24 Nov</button>
          <button className={day === 'day10' ? 'on' : ''} onClick={() => setDay('day10')}>Day 10 · 3 Dec</button>
        </div>
        <div className="spacer" />
        <span className="small muted">Refreshes every 3 seconds</span>
      </header>
      <main className="pharm-grid">
        <section className="panel">
          <div className="panel-head"><div className="panel-title">Open requests</div><span className="chip">{list.length}</span></div>
          <div className="trace-body">
            {list.length === 0 && <div className="empty">Nothing is waiting for review.</div>}
            {list.map((r) => (
              <button key={r.id} className={'queue-item ' + (sel?.id === r.id ? 'on' : '')} onClick={() => open(r.id)}>
                <span className="kind">{KIND[r.kind] || r.kind} · #{r.id}</span>
                <span className="strong">{r.customer_name}{r.member_name && r.relation !== 'self' ? ` for ${r.member_name}` : ''}</span>
                <span className="small muted">{r.summary}</span>
              </button>
            ))}
          </div>
        </section>
        <section className="panel">
          <div className="panel-head"><div className="panel-title">{sel ? `${KIND[sel.kind]} #${sel.id}` : 'Details'}</div></div>
          {!sel && <div className="empty">Select a request to review it.</div>}
          {sel && (
            <div className="detail-body">
              <div className="card-sub">{sel.summary}</div>
              {sel.order && (
                <table className="table"><thead><tr><th>Product</th><th>Qty</th><th>Unit price</th></tr></thead><tbody>
                  {sel.order.items.map((i) => <tr key={i.product_id}><td>Product {i.product_id}</td><td>{i.qty}</td><td>{rupees(i.price_paise)}</td></tr>)}
                  <tr><td className="strong">Order #{sel.order.id} · {sel.order.status}</td><td /><td className="strong">{rupees(sel.order.total_paise)}</td></tr>
                </tbody></table>
              )}
              {sel.upload && (
                <>
                  <div className="card-kicker">AI draft reading (pending)</div>
                  {sel.upload.lines.map((l, i) => (
                    <div key={i} className="draft-line"><span>{l.text}{l.product_id ? '' : ' (no catalogue match)'}</span>
                      <span className={'conf ' + (l.confidence < 0.7 ? 'low' : '')}>{Math.round(l.confidence * 100)}% confidence</span></div>
                  ))}
                  {sel.upload.flags.map((f, i) => <div key={i} className="notice bad"><Alert size={16} /><span>{f.text}</span></div>)}
                </>
              )}
              {sel.messages?.map((m) => <div key={m.id} className="thread-msg"><b>{m.author}</b>: {m.text}</div>)}
              <textarea value={note} onChange={(e) => setNote(e.target.value)} placeholder="Add a note or reply to the customer" />
              <div className="row">
                {sel.kind !== 'chat' && <button className="btn primary" onClick={() => decide('approve')}>Approve</button>}
                {sel.kind !== 'chat' && <button className="btn danger" onClick={() => decide('reject')}>Reject</button>}
                <button className="btn" onClick={reply}>Send reply</button>
                {sel.kind === 'chat' && <button className="btn" onClick={() => decide('approve')}>Mark resolved</button>}
              </div>
            </div>
          )}
        </section>
      </main>
    </div>
  )
}
