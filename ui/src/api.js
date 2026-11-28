// Thin client for siru-ai-service (via the dev-server gateway at /api) and the mock platform (/platform).

export const DAYS = { day1: '2026-11-24', day10: '2026-12-03' }

function headers(customer, today) {
  return { 'Content-Type': 'application/json', 'X-Customer-Id': customer, 'X-Siru-Today': today }
}

export function newTurnId() {
  return 'tu_' + crypto.randomUUID().replace(/-/g, '').slice(0, 16)
}

// One streaming turn. If the stream breaks before `done` (e.g. the AI service was killed mid-turn),
// retry the SAME turn_id: the server replays what was already sent and resumes from its checkpoint.
export async function streamTurn(customer, today, body, on, { maxRetries = 30 } = {}) {
  const turnBody = { trace: true, ...body, turn_id: body.turn_id || newTurnId() }
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    let finished = false
    try {
      const res = await fetch('/api/v1/concierge/turn', {
        method: 'POST', headers: headers(customer, today), body: JSON.stringify(turnBody),
      })
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      const reader = res.body.getReader()
      const dec = new TextDecoder()
      let buf = ''
      while (true) {
        const { value, done } = await reader.read()
        if (done) break
        buf += dec.decode(value, { stream: true })
        let i
        while ((i = buf.indexOf('\n\n')) >= 0) {
          const chunk = buf.slice(0, i)
          buf = buf.slice(i + 2)
          let ev = 'message', data = ''
          for (const line of chunk.split('\n')) {
            if (line.startsWith('event: ')) ev = line.slice(7)
            else if (line.startsWith('data: ')) data += line.slice(6)
          }
          const parsed = data ? JSON.parse(data) : {}
          if (ev === 'error' && parsed.code === 'turn_in_progress') throw new Error('in progress')
          on(ev, parsed, { attempt })
          if (ev === 'done') finished = true
        }
      }
      if (finished) return turnBody.turn_id
      throw new Error('stream ended before done')
    } catch (err) {
      if (attempt === maxRetries) { on('error', { code: 'disconnected', message: String(err) }); return null }
      on('reconnecting', { attempt: attempt + 1, reason: String(err.message || err) })
      await new Promise((r) => setTimeout(r, 2000))
    }
  }
}

export async function getThread(customer, today, threadId) {
  const q = threadId ? `?thread_id=${encodeURIComponent(threadId)}` : ''
  const r = await fetch('/api/v1/concierge/thread' + q, { headers: headers(customer, today) })
  return r.json()
}

export async function deleteTurn(customer, today, turnId) {
  return fetch(`/api/v1/concierge/turns/${turnId}`, { method: 'DELETE', headers: headers(customer, today) })
}

export async function deleteThread(customer, today, threadId) {
  return fetch(`/api/v1/concierge/threads/${threadId}`, { method: 'DELETE', headers: headers(customer, today) })
}

export async function getProfile(customer, today) {
  const r = await fetch('/api/v1/concierge/profile', { headers: headers(customer, today) })
  return r.json()
}

export async function refreshOrder(customer, today, orderId) {
  const r = await fetch(`/api/v1/concierge/orders/${orderId}`, { headers: headers(customer, today) })
  return r.json()
}

export async function getMemory(customer, today) {
  const r = await fetch('/api/v1/concierge/memory', { headers: headers(customer, today) })
  return r.json()
}

export async function getLatency(customer, today) {
  const r = await fetch('/api/v1/concierge/metrics/latency', { headers: headers(customer, today) })
  return r.json()
}

// ---- pharmacist view (platform side)
export async function pharmacistRequests(today) {
  const r = await fetch('/platform/v1/pharmacist/requests?status=open', { headers: { 'X-Siru-Today': today } })
  return r.json()
}
export async function pharmacistRequest(id, today) {
  const r = await fetch(`/platform/v1/pharmacist/requests/${id}`, { headers: { 'X-Siru-Today': today } })
  return r.json()
}
export async function pharmacistDecide(id, decision, note, today) {
  const r = await fetch(`/platform/v1/pharmacist/requests/${id}/decision`, {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Siru-Today': today },
    body: JSON.stringify({ decision, note }),
  })
  return r.json()
}
export async function pharmacistReply(id, text, today) {
  const r = await fetch(`/platform/v1/pharmacist/requests/${id}/messages`, {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Siru-Today': today },
    body: JSON.stringify({ author: 'pharmacist', text }),
  })
  return r.json()
}

export const rupees = (paise) => (paise == null ? '' : '₹' + (paise / 100).toFixed(2))

export async function fileToB64(file) {
  const buf = await file.arrayBuffer()
  let s = ''
  const bytes = new Uint8Array(buf)
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  return btoa(s)
}
