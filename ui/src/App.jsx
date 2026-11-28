import React, { useEffect, useRef, useState } from 'react'
import Card from './Cards.jsx'
import Trace from './Trace.jsx'
import { Camera, Clip, External, Mic, Send, Stop } from './Icons.jsx'
import { DAYS, deleteThread, deleteTurn, fileToB64, getLatency, getMemory, getProfile, getThread, newTurnId, refreshOrder, streamTurn } from './api.js'

const CUSTOMERS = [
  { id: 'priya', label: 'Priya Raman', meta: 'English' },
  { id: 'murugan', label: 'Murugan K', meta: 'Tamil, voice-first' },
  { id: 'arjun', label: 'Arjun V', meta: 'English' },
]

export default function App() {
  const [customer, setCustomer] = useState('priya')
  const [day, setDay] = useState('day1')
  const [profile, setProfile] = useState(null)
  const [threadId, setThreadId] = useState(null)
  const [items, setItems] = useState([])
  const [traces, setTraces] = useState({})
  const [order, setOrder] = useState([])
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [input, setInput] = useState('')
  const [member, setMember] = useState('')
  const [recording, setRecording] = useState(null)
  const [audit, setAudit] = useState(null)
  const [latency, setLatency] = useState(null)
  const today = DAYS[day]
  const threadRef = useRef(null)
  const scroller = useRef(null)
  const storeKey = `siru-thread-${customer}-${day}`

  useEffect(() => { threadRef.current = threadId }, [threadId])
  useEffect(() => { scroller.current?.scrollTo(0, 1e9) }, [items])

  // Switching customer or day opens a session: resume a saved thread, else start one with a greeting (F8).
  useEffect(() => {
    let cancelled = false
    setItems([]); setTraces({}); setOrder([]); setThreadId(null); setAudit(null); setMember('')
    getProfile(customer, today).then((p) => !cancelled && setProfile(p))
    const saved = localStorage.getItem(storeKey)
    if (saved) {
      getThread(customer, today, saved).then((t) => {
        if (cancelled || !t.thread) return openSession()
        setThreadId(t.thread.id)
        setItems(t.items.map((it) => ({ ...it, key: it.turn_id + it.role })))
        if (t.running_turn) runTurn({ kind: 'text', turn_id: t.running_turn }, null, t.thread.id)  // crash resume
      })
    } else openSession()
    return () => { cancelled = true }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [customer, day])

  function openSession() { runTurn({ kind: 'open' }, null, null) }

  async function runTurn(body, userText, forceThread) {
    const turnId = body.turn_id || newTurnId()
    const key = turnId + 'assistant'
    if (userText) setItems((p) => [...p, { key: turnId + 'user', role: 'user', text: userText, turn_id: turnId }])
    setItems((p) => [...p, { key, role: 'assistant', text: '', cards: [], turn_id: turnId }])
    setOrder((o) => [turnId, ...o.filter((x) => x !== turnId)])
    setTraces((t) => ({ ...t, [turnId]: t[turnId] || [] }))
    setBusy(true); setStatus('')
    let reset = false
    let spokenText = ''
    let gotAudio = false
    const patch = (fn) => setItems((p) => p.map((it) => (it.key === key ? fn(it) : it)))
    const thread = forceThread !== undefined ? forceThread : threadRef.current
    await streamTurn(customer, today, { ...body, turn_id: turnId, thread_id: thread || undefined }, (ev, data) => {
      if (ev === 'reconnecting') { reset = true; setStatus(`Connection lost — reconnecting (attempt ${data.attempt})…`); return }
      if (reset && (ev === 'text' || ev === 'card')) { reset = false; spokenText = ''; patch((it) => ({ ...it, text: '', cards: [] })) }
      if (ev === 'text') { spokenText += data.text; patch((it) => ({ ...it, text: it.text + data.text })); setStatus('') }
      else if (ev === 'card') {
        const card = data.card
        if (card.type === 'audio') gotAudio = true
        setItems((p) => {
          const has = p.some((it) => it.cards?.some((c) => c.card_id === card.card_id))
          if (has && card.type === 'order_status') {
            return p.map((it) => (it.cards ? { ...it, cards: it.cards.map((c) => (c.card_id === card.card_id ? card : c)) } : it))
          }
          return p.map((it) => (it.key === key ? { ...it, cards: [...it.cards.filter((c) => c.card_id !== card.card_id), card] } : it))
        })
      } else if (ev === 'tool_status') setStatus(data.status === 'running' ? data.label + '…' : '')
      else if (ev === 'error') patch((it) => ({ ...it, error: data.message || data.code }))
      else if (ev === 'done') {
        if (data.thread_id) { setThreadId(data.thread_id); localStorage.setItem(storeKey, data.thread_id) }
        setStatus('')
      }
      if (!['text', 'card', 'tool_status'].includes(ev)) setTraces((t) => ({ ...t, [turnId]: [...(t[turnId] || []), { ev, ...data }] }))
    })
    setBusy(false)
    const spoken = body.kind === 'voice' || (body.kind === 'open' && profile?.language === 'ta')
    if (spoken && !gotAudio && spokenText && 'speechSynthesis' in window) {
      const u = new SpeechSynthesisUtterance(spokenText)
      u.lang = (profile?.language === 'ta') ? 'ta-IN' : 'en-IN'
      window.speechSynthesis.speak(u)
    }
    getLatency(customer, today).then(setLatency).catch(() => {})
  }

  // Order cards waiting on a pharmacist refresh in place (O-7 "status cards that update in place").
  useEffect(() => {
    const id = setInterval(() => {
      items.forEach((it) => it.cards?.forEach((c) => {
        if (c.type === 'order_status' && (c.status === 'awaiting_pharmacist' || (c.status === 'placed' && c.payment_method))) {
          refreshOrder(customer, today, c.order_id).then((r) => {
            if (r.card && (r.card.status !== c.status || (r.card.buttons?.length || 0) !== (c.buttons?.length || 0))) {
              setItems((p) => p.map((x) => (x.cards ? { ...x, cards: x.cards.map((k) => (k.card_id === r.card.card_id ? r.card : k)) } : x)))
            }
          })
        }
      }))
    }, 3000)
    return () => clearInterval(id)
  }, [items, customer, today])

  function send() {
    const text = input.trim()
    if (!text || busy) return
    setInput('')
    runTurn({ kind: 'text', text }, text)
  }

  function onTap(tap) { if (!busy) runTurn({ kind: 'tap', tap }, tap.label) }

  // Voice note: record the audio (for Sarvam on the server) and, where the browser supports it, run Chrome's
  // free Web Speech API at the same time as a fallback transcript when no SARVAM_API_KEY is configured.
  async function toggleRecord() {
    if (recording) { recording.stop(); return }
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    const rec = new MediaRecorder(stream, { mimeType: 'audio/webm' })
    const chunks = []
    let transcript = ''
    let recognizer = null
    let recognizerDone = Promise.resolve()
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition
    if (SR) {
      recognizer = new SR()
      recognizer.lang = profile?.language === 'ta' ? 'ta-IN' : 'en-IN'
      recognizer.continuous = true
      recognizer.interimResults = false
      recognizer.onresult = (e) => {
        for (let i = e.resultIndex; i < e.results.length; i++) if (e.results[i].isFinal) transcript += e.results[i][0].transcript + ' '
      }
      recognizerDone = new Promise((resolve) => { recognizer.onend = resolve; recognizer.onerror = resolve })
      try { recognizer.start() } catch { recognizer = null; recognizerDone = Promise.resolve() }
    }
    rec.ondataavailable = (e) => chunks.push(e.data)
    rec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop())
      setRecording(null)
      if (recognizer) { recognizer.stop(); await Promise.race([recognizerDone, new Promise((r) => setTimeout(r, 2500))]) }
      const blob = new Blob(chunks, { type: 'audio/webm' })
      runTurn({ kind: 'voice', audio_b64: await fileToB64(blob), audio_mime: 'audio/webm',
                browser_transcript: transcript.trim() || undefined }, 'Voice note')
    }
    rec.start(); setRecording(rec)
  }

  async function onAudioFile(e) {
    const f = e.target.files?.[0]; e.target.value = ''
    if (f) runTurn({ kind: 'voice', audio_b64: await fileToB64(f), audio_mime: f.type || 'audio/webm' }, `Voice note (${f.name})`)
  }

  async function onPhoto(e) {
    const f = e.target.files?.[0]; e.target.value = ''
    if (!f) return
    const m = profile?.household?.find((x) => String(x.id) === member)
    runTurn({ kind: 'photo', image_b64: await fileToB64(f), image_mime: f.type || 'image/jpeg', member_id: member ? Number(member) : undefined },
      `Prescription photo${m && m.relation !== 'self' ? ` for ${m.name}` : ''}`)
  }

  async function removeTurn(turnId) {
    if (busy) return
    if (!window.confirm("Delete this message and SIRU's reply?\n\nThis removes them from the chat and from SIRU's servers. "
      + 'Orders, payments and bookings already made are not cancelled, and memories are managed separately.')) return
    const r = await deleteTurn(customer, today, turnId)
    if (r.ok) {
      setItems((p) => p.filter((it) => it.turn_id !== turnId))
      setTraces((t) => { const n = { ...t }; delete n[turnId]; return n })
      setOrder((o) => o.filter((x) => x !== turnId))
    } else setStatus(r.status === 409 ? 'That reply is still being written; try again in a moment.' : 'Could not delete that message.')
  }

  async function removeConversation() {
    if (busy || !threadId) return
    if (!window.confirm("Delete this whole conversation from SIRU's servers?\n\n"
      + 'Orders, payments and bookings are not cancelled, and memories are managed separately.')) return
    const r = await deleteThread(customer, today, threadId)
    if (r.ok) newChat()
    else setStatus('Could not delete the conversation.')
  }

  function newChat() { localStorage.removeItem(storeKey); setItems([]); setTraces({}); setOrder([]); setThreadId(null); runTurn({ kind: 'open' }, null, null) }

  const cust = CUSTOMERS.find((c) => c.id === customer)
  const initials = (profile?.name || cust.label).split(' ').map((w) => w[0]).join('').slice(0, 2)

  return (
    <div>
      <header className="appbar">
        <div className="logo"><div className="logo-mark">S</div><div className="logo-text">SIRU <span>Concierge</span></div></div>
        <div className="controls">
          <label className="field"><span className="field-label">Customer</span>
            <select className="select" value={customer} onChange={(e) => setCustomer(e.target.value)}>
              {CUSTOMERS.map((c) => <option key={c.id} value={c.id}>{c.label} ({c.meta})</option>)}
            </select>
          </label>
          <div className="seg" role="tablist" aria-label="Simulated day">
            <button className={day === 'day1' ? 'on' : ''} onClick={() => setDay('day1')}>Day 1 · 24 Nov</button>
            <button className={day === 'day10' ? 'on' : ''} onClick={() => setDay('day10')}>Day 10 · 3 Dec</button>
          </div>
        </div>
        <div className="spacer" />
        {threadId && <span className="thread-id mono">{threadId}</span>}
        <button className="btn" onClick={newChat}>New chat</button>
        <button className="btn" onClick={() => getMemory(customer, today).then(setAudit)}>Memory and audit</button>
        <a className="btn" href="#pharmacist" target="_blank" rel="noreferrer">Pharmacist view <External size={14} /></a>
      </header>
      <main className="workspace">
        <section className="panel">
          <div className="panel-head">
            <div className="avatar">{initials}</div>
            <div className="who"><span className="strong">{profile?.name || cust.label}</span>
              <span className="small muted">{new Date(today).toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })}</span></div>
            <div className="spacer" />
            <span className="chip">{profile?.language === 'ta' ? 'Tamil' : 'English'}</span>
            <button className="btn sm ghost" onClick={removeConversation} disabled={busy || !threadId} title="Delete this conversation">Delete conversation</button>
          </div>
          <div className="chat" ref={scroller}>
            {items.map((it) => (
              <div key={it.key} className={'msg ' + it.role}>
                {it.text && <div className="bubble">{it.text}</div>}
                {it.cards?.map((c) => <Card key={c.card_id} card={c} onTap={onTap} busy={busy} />)}
                {it.error && <div className="inline-error">{it.error}</div>}
                {it.turn_id && (it.role === 'user' || !items.some((x) => x.turn_id === it.turn_id && x.role === 'user')) && (
                  <button className="msg-action" onClick={() => removeTurn(it.turn_id)} disabled={busy}
                    title="Delete this message and SIRU's reply">Delete</button>
                )}
              </div>
            ))}
            {status && <div className="statusline"><span className="dot" />{status}</div>}
          </div>
          <div className="composer">
            <div className="composer-row">
              <label className="icon-btn" title="Upload a prescription photo"><Camera /><input id="photo-input" type="file" accept="image/*" hidden onChange={onPhoto} /></label>
              <label className="icon-btn" title="Upload a voice note file"><Clip /><input type="file" accept="audio/*" hidden onChange={onAudioFile} /></label>
              <button className={'icon-btn ' + (recording ? 'rec' : '')} onClick={toggleRecord} title={recording ? 'Stop and send' : 'Record a voice note'}>{recording ? <Stop /> : <Mic />}</button>
              <input className="text" value={input} placeholder={recording ? 'Listening…' : (profile?.language === 'ta' ? 'செய்தி அனுப்பவும்' : 'Message SIRU')}
                onChange={(e) => setInput(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && send()} />
              <button className="send" onClick={send} disabled={busy || !input.trim()} title="Send"><Send /></button>
            </div>
            {profile?.household?.length > 1 && (
              <div className="composer-meta">
                <span>Prescription photo is for</span>
                <select className="select" value={member} onChange={(e) => setMember(e.target.value)}>
                  <option value="">Detect from photo</option>
                  {profile.household.map((m) => <option key={m.id} value={m.id}>{m.name}{m.relation !== 'self' ? ` (${m.relation})` : ''}</option>)}
                </select>
              </div>
            )}
          </div>
        </section>
        <Trace order={order} traces={traces} latency={latency} audit={audit} onCloseAudit={() => setAudit(null)} />
      </main>
    </div>
  )
}
