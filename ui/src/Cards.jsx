import React from 'react'
import { rupees } from './api.js'
import { Alert, Phone } from './Icons.jsx'

// Every number on a card comes straight from the platform response; the UI only formats paise as rupees.

const STATUS = {
  awaiting_pharmacist: 'Pharmacist review', placed: 'Placed', paid: 'Paid', delivered: 'Delivered',
  rejected: 'Rejected', booked: 'Booked',
}
const forWhom = (m) => (m && m.relation && m.relation !== 'self' ? `For ${m.name}` : null)
const time = (iso) => new Date(iso).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit', timeZone: 'Asia/Kolkata' })

function Head({ kicker, title, sub, right }) {
  return (
    <div className="row" style={{ justifyContent: 'space-between', alignItems: 'flex-start' }}>
      <div>
        <div className="card-kicker">{kicker}</div>
        {title && <div className="card-title">{title}</div>}
        {sub && <div className="card-sub">{sub}</div>}
      </div>
      {right}
    </div>
  )
}

const tapOf = (b) => ({ action: b.action, card_id: b.card_id, payload: b.payload || {}, label: b.label })

export default function Card({ card: c, onTap, busy }) {
  switch (c.type) {
    case 'emergency':
      return (
        <div className="card alert">
          <Head kicker="Emergency" title={c.title} />
          <div className="small">{c.body}</div>
          <a className="emergency-call" href="tel:108"><Phone size={16} />{c.buttons?.[0]?.label || 'Call 108'}</a>
        </div>
      )

    case 'bill':
      return (
        <div className="card">
          <Head kicker="Bill" title={c.pharmacy} sub={forWhom(c.for_member)} />
          <table className="lines"><tbody>
            {c.lines.map((l) => (
              <tr key={l.product_id}>
                <td>{l.name} <span className="muted">× {l.qty}</span>{l.prescription_required && <span className="tag">Rx</span>}</td>
                <td className="num">{rupees(l.line_total_paise)}</td>
              </tr>
            ))}
            <tr className="sub"><td>Delivery</td><td className="num">{rupees(c.delivery_paise)}</td></tr>
            <tr className="total"><td>Total</td><td className="num">{rupees(c.total_paise)}</td></tr>
          </tbody></table>
          {c.note && <div className="notice">{c.note}</div>}
          {c.buttons.map((b) => (
            <button key={b.card_id} className="btn primary block" disabled={busy} onClick={() => onTap(tapOf(b))}>{b.label}</button>
          ))}
        </div>
      )

    case 'order_status':
      return (
        <div className="card">
          <Head kicker={`Order #${c.order_id}`} title={c.pharmacy} sub={forWhom(c.for_member)}
            right={<span className={'badge b-' + c.status}>{STATUS[c.status] || c.status}</span>} />
          <table className="lines"><tbody>
            {c.lines.map((l) => <tr key={l.product_id}><td>{l.name} <span className="muted">× {l.qty}</span></td><td className="num">{rupees(l.line_total_paise)}</td></tr>)}
            <tr className="total"><td>Total{c.payment_method ? ` · ${c.payment_method === 'cod' ? 'Cash on delivery' : 'UPI'}` : ''}</td><td className="num">{rupees(c.total_paise)}</td></tr>
          </tbody></table>
          {c.status === 'awaiting_pharmacist' && <div className="notice info">A pharmacist is checking the prescription items. Payment opens after approval.</div>}
          {c.buttons?.length > 0 && <div className="row">{c.buttons.map((b, i) => (
            <button key={i} className={'btn ' + (i === 0 ? 'primary' : '')} disabled={busy} onClick={() => onTap(tapOf(b))}>{b.label}</button>
          ))}</div>}
        </div>
      )

    case 'side_by_side':
      return (
        <div className="card">
          <Head kicker="Same medicine, different brands" title={c.generic_name} sub={c.for_member ? `For ${c.for_member}` : null} />
          <div className="compare">
            {c.items.map((it) => (
              <div key={it.product_id} className="compare-col">
                <div><div className="strong">{it.name}</div><div className="small muted">{it.pack}</div></div>
                {it.price_hidden ? <div className="notice">Needs a prescription</div> :
                  it.offers.map((o) => (
                    <div key={o.pharmacy_id} className="offer"><span className="muted">{o.pharmacy}</span>
                      <span className="num">{o.in_stock ? rupees(o.price_paise) : 'Out of stock'}</span></div>
                  ))}
                <button className="btn sm" disabled={busy} onClick={() => onTap({ action: 'choose_product', card_id: c.card_id,
                  payload: { product_id: it.product_id, name: it.name }, label: `Choose ${it.name}` })}>Choose</button>
              </div>
            ))}
          </div>
          <div className="small muted">Shown side by side. SIRU never switches a brand for you.</div>
        </div>
      )

    case 'pharmacy_choice':
      return (
        <div className="card">
          <Head kicker="Choose a pharmacy" sub={c.rule} />
          {c.options.map((o) => (
            <button key={o.pharmacy_id} className="choice" disabled={busy || !o.all_in_stock}
              onClick={() => onTap({ action: 'select_pharmacy', card_id: c.card_id, payload: { pharmacy_id: o.pharmacy_id, name: o.name }, label: `Use ${o.name}` })}>
              <span className="choice-head"><span>{o.name}</span><span className="rank">#{o.rank}</span></span>
              <span className="small muted">{o.reasons.join(' · ')}</span>
            </button>
          ))}
        </div>
      )

    case 'prescription_required':
      return (
        <div className="card rx">
          <Head kicker="Prescription required" title={c.product} sub={[c.generic_name, c.for_member && `for ${c.for_member}`].filter(Boolean).join(' · ')} />
          <div className="small">{c.message} No price is shown without a valid prescription.</div>
          <div className="row">
            <button className="btn sm" onClick={() => document.getElementById('photo-input')?.click()}>Upload prescription</button>
            <button className="btn sm" disabled={busy} onClick={() => onTap({ action: 'connect_pharmacist', card_id: c.card_id, payload: { product: c.product }, label: 'Talk to a pharmacist' })}>Talk to a pharmacist</button>
          </div>
        </div>
      )

    case 'prescription_draft':
      return (
        <div className="card rx">
          <Head kicker="Prescription draft" title="AI reading, not verified" sub={c.for_member ? `For ${c.for_member}` : null} />
          {c.lines.map((l, i) => (
            <div key={i} className="draft-line"><span>{l.text}</span>
              <span className={'conf ' + (l.confidence < 0.7 ? 'low' : '')}>{Math.round(l.confidence * 100)}% confidence</span></div>
          ))}
          {c.flags?.map((f, i) => <div key={i} className="notice bad"><Alert size={16} /><span>{f.text}</span></div>)}
          <div className="notice info">Pending pharmacist verification. Nothing can be ordered from a draft.</div>
        </div>
      )

    case 'doctors':
      return (
        <div className="card">
          <Head kicker="Doctors available" sub={c.date} />
          {c.doctors.map((d) => (
            <div key={d.doctor_id} className="compare-col">
              <div className="row" style={{ justifyContent: 'space-between' }}>
                <div><div className="strong">{d.name}</div><div className="small muted" style={{ textTransform: 'capitalize' }}>{d.speciality}</div></div>
                <div className="num small">{rupees(d.fee_paise)}</div>
              </div>
              <div className="slots">{d.buttons.map((b) => (
                <button key={b.card_id} className="btn sm" disabled={busy} onClick={() => onTap({ ...tapOf(b), label: `Book ${d.name} at ${time(b.label)}` })}>{time(b.label)}</button>
              ))}</div>
            </div>
          ))}
        </div>
      )

    case 'appointment':
      return (
        <div className="card">
          <Head kicker="Appointment" title={c.doctor} sub={new Date(c.starts_at).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Kolkata' })}
            right={<span className="badge b-booked">Booked</span>} />
          <div className="small muted">Consultation fee {rupees(c.fee_paise)}</div>
        </div>
      )

    case 'memories':
      return (
        <div className="card">
          <Head kicker="What SIRU keeps about you" sub={'Consents: ' + Object.entries(c.consents).map(([k, v]) => `${k} ${v.replace('_', ' ')}`).join(' · ')} />
          {c.items.length === 0 && <div className="small muted">Nothing is kept.</div>}
          {c.items.map((m) => (
            <div key={m.memory_id} className="mem">
              <div>
                <div><span className={'tier t-' + m.tier}>{m.tier}</span>{m.text}</div>
                <div className="small muted">About {m.about} · {m.source} · kept {m.keep_until.startsWith('until') ? m.keep_until : 'until ' + m.keep_until}</div>
              </div>
              <button className="btn sm" disabled={busy} onClick={() => onTap({ action: 'forget_memory', card_id: c.card_id, payload: { memory_id: m.memory_id }, label: `Delete "${m.text}"` })}>Delete</button>
            </div>
          ))}
          {c.items.length > 0 && <button className="btn danger sm" disabled={busy}
            onClick={() => onTap({ action: 'forget_all', card_id: c.card_id, payload: {}, label: 'Forget everything' })}>Forget everything</button>}
        </div>
      )

    case 'pharmacist_chat':
      return (
        <div className="card">
          <Head kicker="Pharmacist" title={`Request #${c.request_id}`} />
          <div className="small muted">{c.status}</div>
        </div>
      )

    case 'transcript':
      return (
        <div className="card">
          <div className="card-kicker">Voice note transcript</div>
          <div className="quote">“{c.text}”</div>
        </div>
      )

    case 'audio':
      return <audio className="audio" controls autoPlay src={`data:${c.mime};base64,${c.audio_b64}`} />

    default:
      return <div className="card"><pre className="small">{JSON.stringify(c, null, 2)}</pre></div>
  }
}
